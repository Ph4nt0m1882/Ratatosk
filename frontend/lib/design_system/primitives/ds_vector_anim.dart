import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/foundation.dart' show SynchronousFuture;
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart' show rootBundle;
import 'package:material_ui/material_ui.dart';

/// Luminance-based palette to dynamically recolor grayscale low-poly vector icons
/// to match any active Ratatosk theme or universe accent.
class DsLowPolyPalette {
  const DsLowPolyPalette({
    required this.dark,
    required this.mid,
    required this.light,
  });

  final Color dark;
  final Color mid;
  final Color light;

  factory DsLowPolyPalette.fromAccent(Color accent, {required bool isDark}) {
    final hsl = HSLColor.fromColor(accent);
    final dark = hsl
        .withLightness(
          (hsl.lightness * (isDark ? 0.28 : 0.34)).clamp(0.06, 0.35),
        )
        .withSaturation((hsl.saturation * 0.9).clamp(0.0, 1.0))
        .toColor();
    final light = hsl
        .withLightness(
          (hsl.lightness + (isDark ? 0.34 : 0.30)).clamp(0.62, 0.94),
        )
        .withSaturation((hsl.saturation * 0.85).clamp(0.0, 1.0))
        .toColor();
    return DsLowPolyPalette(dark: dark, mid: accent, light: light);
  }

  Color mapLuminance(double luma) {
    final l = luma.clamp(0.0, 1.0);
    if (l < 0.5) {
      return Color.lerp(dark, mid, l / 0.5)!;
    }
    return Color.lerp(mid, light, (l - 0.5) / 0.5)!;
  }
}

class DsVectorHole {
  const DsVectorHole({
    required this.nx,
    required this.ny,
    required this.nw,
    required this.nh,
  });

  final double nx;
  final double ny;
  final double nw;
  final double nh;

  Offset get center => Offset(nx, ny);
}

class DsVectorFacet {
  const DsVectorFacet({
    required this.path,
    required this.originalColor,
    required this.luma,
  });

  final Path path;
  final Color originalColor;
  final double luma;
}

class DsVectorFrame {
  const DsVectorFrame(this.facets);
  final List<DsVectorFacet> facets;
}

/// Parsed `.avsvg.json` pack produced by `tools/flow_to_vector.py`.
class DsVectorAnimData {
  const DsVectorAnimData({
    required this.viewBox,
    required this.fps,
    required this.frames,
    this.monochrome = false,
    this.holes = const [],
    this.bodyRect,
    this.lastHoles = const [],
    this.lastBodyRect,
  });

  final double viewBox;
  final double fps;
  final List<DsVectorFrame> frames;
  final bool monochrome;
  final List<DsVectorHole> holes;
  final Rect? bodyRect;
  final List<DsVectorHole> lastHoles;
  final Rect? lastBodyRect;

  /// Safe interior body plate (normalized in viewBox space) enclosing the punched holes
  /// while staying completely inside the opaque silhouette of the icon.
  Rect interiorMaskFor({bool useLastFrame = false}) {
    final rect = (useLastFrame ? lastBodyRect : bodyRect) ?? bodyRect;
    if (rect == null) {
      return const Rect.fromLTRB(0.14, 0.32, 0.86, 0.62);
    }
    return Rect.fromLTRB(
      rect.left + rect.width * 0.09,
      rect.top + rect.height * 0.16,
      rect.right - rect.width * 0.09,
      rect.top + rect.height * 0.72,
    );
  }

  DsVectorHole? primaryHole({bool useLastFrame = false}) {
    final list = useLastFrame && lastHoles.isNotEmpty ? lastHoles : holes;
    return list.isNotEmpty ? list.first : null;
  }

  static final Map<String, Future<DsVectorAnimData>> _inFlight = {};
  static final Map<String, DsVectorAnimData> _resolved = {};

  static DsVectorAnimData? peekCached(String assetPath) => _resolved[assetPath];

  static DsVectorAnimData cacheJsonString(String assetPath, String rawJson) {
    final data = DsVectorAnimData.fromJsonString(rawJson);
    _resolved[assetPath] = data;
    return data;
  }

  static Future<DsVectorAnimData> loadFromAsset(String assetPath) {
    final existing = _resolved[assetPath];
    if (existing != null) return SynchronousFuture<DsVectorAnimData>(existing);
    return _inFlight.putIfAbsent(assetPath, () async {
      try {
        final raw = await rootBundle.loadString(assetPath);
        return cacheJsonString(assetPath, raw);
      } finally {
        _inFlight.remove(assetPath);
      }
    });
  }

  static List<DsVectorHole> _parseHoles(Object? raw) {
    final list = (raw as List?) ?? const [];
    return [
      for (final h in list.whereType<Map<String, dynamic>>())
        DsVectorHole(
          nx: (h['nx'] as num?)?.toDouble() ?? 0.5,
          ny: (h['ny'] as num?)?.toDouble() ?? 0.5,
          nw: (h['nw'] as num?)?.toDouble() ?? 0.1,
          nh: (h['nh'] as num?)?.toDouble() ?? 0.1,
        ),
    ];
  }

  static Rect? _parseRect(Object? raw) {
    if (raw is! List || raw.length != 4) return null;
    return Rect.fromLTRB(
      (raw[0] as num).toDouble(),
      (raw[1] as num).toDouble(),
      (raw[2] as num).toDouble(),
      (raw[3] as num).toDouble(),
    );
  }

  factory DsVectorAnimData.fromJsonString(String rawJson) {
    final map = jsonDecode(rawJson) as Map<String, dynamic>;
    final viewBox = (map['viewBox'] as num?)?.toDouble() ?? 512.0;
    final fps = (map['fps'] as num?)?.toDouble() ?? 16.0;
    final monochrome = (map['monochrome'] as bool?) ?? false;
    final holes = _parseHoles(map['holes']);
    final bodyRect = _parseRect(map['bodyRect']);
    final lastHoles = _parseHoles(map['lastHoles']);
    final lastBodyRect = _parseRect(map['lastBodyRect']);
    final rawFrames = (map['frames'] as List?) ?? const [];

    final frames = <DsVectorFrame>[];
    for (final f in rawFrames) {
      final rawPaths =
          ((f as Map<String, dynamic>)['paths'] as List?) ?? const [];
      final facets = <DsVectorFacet>[];
      for (final p in rawPaths) {
        final pm = p as Map<String, dynamic>;
        final d = pm['d'] as String? ?? '';
        final tx = (pm['tx'] as num?)?.toDouble() ?? 0.0;
        final ty = (pm['ty'] as num?)?.toDouble() ?? 0.0;
        final fillStr = (pm['fill'] as String? ?? '#888888').replaceFirst(
          '#',
          '',
        );
        final hex = int.tryParse(fillStr, radix: 16) ?? 0x888888;
        final luma = (pm['luma'] as num?)?.toDouble() ?? 0.5;
        final path = _parseSvgPath(d, tx: tx, ty: ty);
        facets.add(
          DsVectorFacet(
            path: path,
            originalColor: Color(0xFF000000 | hex),
            luma: luma,
          ),
        );
      }
      frames.add(DsVectorFrame(facets));
    }
    return DsVectorAnimData(
      viewBox: viewBox,
      fps: fps,
      frames: frames,
      monochrome: monochrome,
      holes: holes,
      bodyRect: bodyRect,
      lastHoles: lastHoles,
      lastBodyRect: lastBodyRect,
    );
  }

  /// Paint a single frame onto [canvas] with infinite vector precision (also used by Portal Zoom).
  void paintFrame(
    Canvas canvas, {
    required int frameIndex,
    DsLowPolyPalette? palette,
    double strokeWidth = 0.4,
  }) {
    if (frames.isEmpty) return;
    final frame = frames[frameIndex.clamp(0, frames.length - 1)];
    final effectiveStroke = monochrome ? 0.0 : strokeWidth;
    final fillPaint = Paint()..style = PaintingStyle.fill;
    final strokePaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = effectiveStroke
      ..strokeJoin = StrokeJoin.round;

    for (final facet in frame.facets) {
      final color = palette?.mapLuminance(facet.luma) ?? facet.originalColor;
      fillPaint.color = color;
      canvas.drawPath(facet.path, fillPaint);
      if (effectiveStroke > 0) {
        strokePaint.color = color;
        canvas.drawPath(facet.path, strokePaint);
      }
    }
  }

  /// Fast parser supporting M/m, L/l, H/h, V/v, C/c, Q/q, Z/z commands + cutout subpaths.
  static Path _parseSvgPath(String d, {double tx = 0.0, double ty = 0.0}) {
    final tokenRe = RegExp(
      r'[MmLlHhVvCcQqZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?',
    );
    final tokens = tokenRe.allMatches(d).map((m) => m.group(0)!).toList();
    final path = Path()..fillType = PathFillType.evenOdd;
    var cmd = 'M';
    var cx = 0.0;
    var cy = 0.0;
    var sx = 0.0;
    var sy = 0.0;
    var hasSubpathMove = false;
    var i = 0;

    double next() => double.parse(tokens[i++]);

    while (i < tokens.length) {
      final t = tokens[i];
      if (t.length == 1 && 'MmLlHhVvCcQqZz'.contains(t)) {
        cmd = t;
        i++;
        if (cmd == 'Z' || cmd == 'z') {
          path.close();
          cx = sx;
          cy = sy;
          hasSubpathMove = false;
        }
        continue;
      }
      switch (cmd) {
        case 'M':
          cx = next();
          cy = next();
          sx = cx;
          sy = cy;
          hasSubpathMove = true;
          path.moveTo(cx + tx, cy + ty);
          cmd = 'L';
        case 'm':
          cx += next();
          cy += next();
          sx = cx;
          sy = cy;
          hasSubpathMove = true;
          path.moveTo(cx + tx, cy + ty);
          cmd = 'l';
        case 'L':
          cx = next();
          cy = next();
          if (!hasSubpathMove) {
            sx = cx;
            sy = cy;
            hasSubpathMove = true;
            path.moveTo(cx + tx, cy + ty);
          } else {
            path.lineTo(cx + tx, cy + ty);
          }
        case 'l':
          cx += next();
          cy += next();
          if (!hasSubpathMove) {
            sx = cx;
            sy = cy;
            hasSubpathMove = true;
            path.moveTo(cx + tx, cy + ty);
          } else {
            path.lineTo(cx + tx, cy + ty);
          }
        case 'H':
          cx = next();
          path.lineTo(cx + tx, cy + ty);
        case 'h':
          cx += next();
          path.lineTo(cx + tx, cy + ty);
        case 'V':
          cy = next();
          path.lineTo(cx + tx, cy + ty);
        case 'v':
          cy += next();
          path.lineTo(cx + tx, cy + ty);
        case 'C':
          final x1 = next(), y1 = next(), x2 = next(), y2 = next();
          cx = next();
          cy = next();
          path.cubicTo(x1 + tx, y1 + ty, x2 + tx, y2 + ty, cx + tx, cy + ty);
        case 'c':
          final x1 = cx + next(), y1 = cy + next();
          final x2 = cx + next(), y2 = cy + next();
          cx += next();
          cy += next();
          path.cubicTo(x1 + tx, y1 + ty, x2 + tx, y2 + ty, cx + tx, cy + ty);
        case 'Q':
          final x1 = next(), y1 = next();
          cx = next();
          cy = next();
          path.quadraticBezierTo(x1 + tx, y1 + ty, cx + tx, cy + ty);
        case 'q':
          final x1 = cx + next(), y1 = cy + next();
          cx += next();
          cy += next();
          path.quadraticBezierTo(x1 + tx, y1 + ty, cx + tx, cy + ty);
        default:
          i++;
      }
    }
    return path;
  }
}

/// Renders a static or animated `.avsvg.json` vector pack at 60/120fps with
/// optional dynamic theme recoloring, one-shot completion callback, and 0% idle CPU when paused.
class DsVectorAnim extends StatefulWidget {
  const DsVectorAnim({
    super.key,
    required this.assetPath,
    this.size = 44,
    this.playing = false,
    this.loop = true,
    this.playbackSpeed = 1.0,
    this.onCompleted,
    this.palette,
    this.fallback,
  });

  final String assetPath;
  final double size;
  final bool playing;
  final bool loop;
  final double playbackSpeed;
  final VoidCallback? onCompleted;
  final DsLowPolyPalette? palette;
  final Widget? fallback;

  @override
  State<DsVectorAnim> createState() => _DsVectorAnimState();
}

class _DsVectorAnimState extends State<DsVectorAnim>
    with SingleTickerProviderStateMixin {
  final ValueNotifier<int> _frameIndex = ValueNotifier<int>(0);
  late final Ticker _ticker;
  DsVectorAnimData? _data;
  double _elapsedSec = 0.0;
  Duration _lastTick = Duration.zero;
  bool _completedFired = false;

  @override
  void initState() {
    super.initState();
    _data = DsVectorAnimData.peekCached(widget.assetPath);
    if (_data == null) _load();
    _ticker = createTicker(_onTick);
    _syncTicker(resetProgress: true);
  }

  @override
  void didUpdateWidget(covariant DsVectorAnim oldWidget) {
    super.didUpdateWidget(oldWidget);
    final assetChanged = oldWidget.assetPath != widget.assetPath;
    if (assetChanged) {
      _data = DsVectorAnimData.peekCached(widget.assetPath);
      if (_data == null) _load();
    }
    if (assetChanged ||
        oldWidget.playing != widget.playing ||
        oldWidget.loop != widget.loop) {
      _syncTicker(resetProgress: assetChanged || !widget.playing || !oldWidget.playing);
    }
  }

  Future<void> _load() async {
    final loaded = await DsVectorAnimData.loadFromAsset(widget.assetPath);
    if (!mounted) return;
    setState(() => _data = loaded);
    _syncTicker(resetProgress: false);
  }

  void _syncTicker({required bool resetProgress}) {
    if (resetProgress) {
      _elapsedSec = 0.0;
      _completedFired = false;
      _frameIndex.value = 0;
    }
    final data = _data;
    final canAnimate =
        widget.playing &&
        !_completedFired &&
        data != null &&
        data.frames.length > 1 &&
        data.fps > 0;
    if (canAnimate && !_ticker.isActive) {
      _lastTick = Duration.zero;
      _ticker.start();
    } else if (!canAnimate && _ticker.isActive) {
      _ticker.stop();
      if (!widget.playing) {
        _elapsedSec = 0.0;
        _frameIndex.value = 0;
      }
    }
  }

  void _onTick(Duration elapsed) {
    final data = _data;
    if (data == null || data.frames.length <= 1 || data.fps <= 0) return;
    final dt = _lastTick == Duration.zero
        ? 0.016
        : (elapsed - _lastTick).inMicroseconds / 1e6;
    _lastTick = elapsed;
    _elapsedSec += dt.clamp(0.0, 0.1) * widget.playbackSpeed;

    final rawFrame = (_elapsedSec * data.fps).floor();
    if (!widget.loop && rawFrame >= data.frames.length - 1) {
      _frameIndex.value = data.frames.length - 1;
      _ticker.stop();
      if (!_completedFired) {
        _completedFired = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) widget.onCompleted?.call();
        });
      }
      return;
    }

    final idx = rawFrame % data.frames.length;
    if (idx != _frameIndex.value) {
      _frameIndex.value = idx;
    }
  }

  @override
  void dispose() {
    _ticker.dispose();
    _frameIndex.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final data = _data;
    if (data == null || data.frames.isEmpty) {
      return widget.fallback ??
          SizedBox(width: widget.size, height: widget.size);
    }
    return RepaintBoundary(
      child: SizedBox(
        width: widget.size,
        height: widget.size,
        child: CustomPaint(
          painter: _DsVectorAnimPainter(
            data: data,
            frameIndex: _frameIndex,
            palette: widget.palette,
          ),
        ),
      ),
    );
  }
}

class _DsVectorAnimPainter extends CustomPainter {
  _DsVectorAnimPainter({
    required this.data,
    required this.frameIndex,
    required this.palette,
  }) : super(repaint: frameIndex);

  final DsVectorAnimData data;
  final ValueNotifier<int> frameIndex;
  final DsLowPolyPalette? palette;

  @override
  void paint(Canvas canvas, Size size) {
    final scale = math.min(size.width, size.height) / data.viewBox;
    canvas.save();
    canvas.scale(scale, scale);
    data.paintFrame(
      canvas,
      frameIndex: frameIndex.value,
      palette: palette,
      strokeWidth: 0.4,
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _DsVectorAnimPainter oldDelegate) {
    return oldDelegate.data != data || oldDelegate.palette != palette;
  }
}
