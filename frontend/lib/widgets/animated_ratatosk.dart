import 'dart:math' as math;
import 'package:flutter/foundation.dart' show SynchronousFuture;
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart' show rootBundle;
import 'package:material_ui/material_ui.dart';

enum _BodyPart {
  farHindLeg,
  farFrontLeg,
  tail,
  bodyAndHead,
  nearHindLeg,
  nearFrontLeg,
}

class _RatatoskPolygon {
  const _RatatoskPolygon({
    required this.id,
    required this.part,
    required this.color,
    required this.points,
  });

  final int id;
  final _BodyPart part;
  final Color color;
  final List<Offset> points;
}

/// Maillage vectoriel extrait une seule fois depuis ratatosk.svg (512x512).
class RatatoskMesh {
  const RatatoskMesh._(this._polygons);

  final List<_RatatoskPolygon> _polygons;
  int get polygonCount => _polygons.length;

  static final Map<String, Future<RatatoskMesh>> _inFlight = {};
  static final Map<String, RatatoskMesh> _resolved = {};

  static RatatoskMesh? peekCached(String assetPath) => _resolved[assetPath];

  static RatatoskMesh cacheSvgString(String assetPath, String rawSvg) {
    final mesh = RatatoskMesh.fromSvgString(rawSvg);
    _resolved[assetPath] = mesh;
    return mesh;
  }

  static Future<RatatoskMesh> loadFromAsset(String assetPath) {
    final existing = _resolved[assetPath];
    if (existing != null) return SynchronousFuture<RatatoskMesh>(existing);
    return _inFlight.putIfAbsent(assetPath, () async {
      try {
        final rawSvg = await rootBundle.loadString(assetPath);
        return cacheSvgString(assetPath, rawSvg);
      } finally {
        _inFlight.remove(assetPath);
      }
    });
  }

  // Groupes anatomiques relevés sur ratatosk.svg
  static const Set<int> _farHindLegIds = {123, 124, 130, 132, 133, 134, 135};
  static const Set<int> _farFrontLegIds = {84, 87, 88, 89, 90, 91, 92};
  static const Set<int> _tailIds = {
    146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156, 157, 158, 159, 160,
  };
  static const Set<int> _nearHindLegIds = {
    127, 128, 129, 131, 136, 137, 138, 139, 140, 141, 142, 143, 144, 145,
  };
  static const Set<int> _nearFrontLegIds = {
    96, 97, 98, 99, 100, 101, 102, 103, 104, 105, 106, 111, 112,
  };

  factory RatatoskMesh.fromSvgString(String svgContent) {
    final pathTagRegex = RegExp(
      r'<path\b([^>]*)/?>',
      multiLine: true,
      dotAll: true,
    );
    final idRegex = RegExp(r'(?:^|\s)id="path(\d+)"');
    final dRegex = RegExp(r'(?:^|\s)d="([^"]+)"');
    final fillRegex = RegExp(r'fill\s*[:=]\s*"?#([0-9a-fA-F]{6})');

    final parsed = <_RatatoskPolygon>[];

    // Polygones d'occlusion arrière (100 % masqués au repos, visibles quand les pattes se croisent)
    parsed.add(
      const _RatatoskPolygon(
        id: -1,
        part: _BodyPart.farHindLeg,
        color: Color(0xFF510328),
        points: [
          Offset(237.43154, 275.05065),
          Offset(184.13382, 340.52655),
          Offset(145.03564, 378.32145),
          Offset(200.14545, 369.94327),
          Offset(238.87127, 330.65891),
        ],
      ),
    );
    parsed.add(
      const _RatatoskPolygon(
        id: -2,
        part: _BodyPart.farFrontLeg,
        color: Color(0xFF560927),
        points: [
          Offset(380.46973, 268.43522),
          Offset(363.61309, 304.03491),
          Offset(407.45807, 298.31987),
          Offset(406.00991, 264.48571),
        ],
      ),
    );

    for (final match in pathTagRegex.allMatches(svgContent)) {
      final attrs = match.group(1) ?? '';
      final idMatch = idRegex.firstMatch(attrs);
      final dMatch = dRegex.firstMatch(attrs);
      final fillMatch = fillRegex.firstMatch(attrs);
      if (idMatch == null || dMatch == null || fillMatch == null) continue;

      final id = int.parse(idMatch.group(1)!);
      final hex = int.parse(fillMatch.group(1)!, radix: 16);
      final points = _parseSvgPolygon(dMatch.group(1)!);
      if (points.length < 3) continue;

      parsed.add(
        _RatatoskPolygon(
          id: id,
          part: _classifyPart(id),
          color: Color(0xFF000000 | hex),
          points: points,
        ),
      );
    }

    // Tri par ordre d'affichage (de l'arrière-plan vers le premier plan)
    parsed.sort((a, b) => a.part.index.compareTo(b.part.index));
    return RatatoskMesh._(parsed);
  }

  static _BodyPart _classifyPart(int id) {
    if (_farHindLegIds.contains(id)) return _BodyPart.farHindLeg;
    if (_farFrontLegIds.contains(id)) return _BodyPart.farFrontLeg;
    if (_tailIds.contains(id)) return _BodyPart.tail;
    if (_nearHindLegIds.contains(id)) return _BodyPart.nearHindLeg;
    if (_nearFrontLegIds.contains(id)) return _BodyPart.nearFrontLeg;
    return _BodyPart.bodyAndHead;
  }

  static List<Offset> _parseSvgPolygon(String d) {
    final tokenRegex = RegExp(
      r'[MmLlHhVvZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?',
    );
    final tokens = tokenRegex.allMatches(d).map((m) => m.group(0)!).toList();
    final points = <Offset>[];
    String cmd = 'M';
    double cx = 0.0;
    double cy = 0.0;
    int i = 0;

    while (i < tokens.length) {
      final t = tokens[i];
      if (t.length == 1 && 'MmLlHhVvZz'.contains(t)) {
        cmd = t;
        i++;
        if (cmd == 'Z' || cmd == 'z') break;
        continue;
      }
      switch (cmd) {
        case 'M':
          cx = double.parse(tokens[i++]);
          cy = double.parse(tokens[i++]);
          points.add(Offset(cx, cy));
          cmd = 'L';
          break;
        case 'm':
          cx += double.parse(tokens[i++]);
          cy += double.parse(tokens[i++]);
          points.add(Offset(cx, cy));
          cmd = 'l';
          break;
        case 'L':
          cx = double.parse(tokens[i++]);
          cy = double.parse(tokens[i++]);
          points.add(Offset(cx, cy));
          break;
        case 'l':
          cx += double.parse(tokens[i++]);
          cy += double.parse(tokens[i++]);
          points.add(Offset(cx, cy));
          break;
        case 'H':
          cx = double.parse(tokens[i++]);
          points.add(Offset(cx, cy));
          break;
        case 'h':
          cx += double.parse(tokens[i++]);
          points.add(Offset(cx, cy));
          break;
        case 'V':
          cy = double.parse(tokens[i++]);
          points.add(Offset(cx, cy));
          break;
        case 'v':
          cy += double.parse(tokens[i++]);
          points.add(Offset(cx, cy));
          break;
        default:
          i++;
      }
    }
    return points;
  }
}

/// Widget multiplateforme animant ratatosk.svg (course fluide + retour au repos).
class AnimatedRatatosk extends StatefulWidget {
  const AnimatedRatatosk({
    super.key,
    this.assetPath = 'assets/brandings/ratatosk.svg',
    this.svgString,
    this.size = 180.0,
    this.running = true,
    this.startFromRest = false,
    this.idleAnimate = false,
    this.period = const Duration(milliseconds: 480),
    this.flipHorizontal = false,
    this.showShadow = true,
  });

  final String assetPath;
  final String? svgString;
  final double size;
  final bool running;
  final bool startFromRest;
  final bool idleAnimate;
  final Duration period;
  final bool flipHorizontal;
  final bool showShadow;

  @override
  State<AnimatedRatatosk> createState() => _AnimatedRatatoskState();
}

class _AnimatedRatatoskState extends State<AnimatedRatatosk>
    with SingleTickerProviderStateMixin {
  final _animState = _RatatoskAnimState();
  late final Ticker _ticker;
  Duration _lastElapsed = Duration.zero;
  RatatoskMesh? _mesh;

  @override
  void initState() {
    super.initState();
    _animState.runBlend = (widget.running && !widget.startFromRest) ? 1.0 : 0.0;
    _mesh = widget.svgString != null
        ? RatatoskMesh.fromSvgString(widget.svgString!)
        : RatatoskMesh.peekCached(widget.assetPath);
    if (_mesh == null) {
      _loadMesh();
    }
    _ticker = createTicker(_onTick);
    if (widget.running || widget.idleAnimate) {
      _ticker.start();
    }
  }

  @override
  void didUpdateWidget(covariant AnimatedRatatosk oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.assetPath != widget.assetPath ||
        oldWidget.svgString != widget.svgString) {
      _loadMesh();
    }
    if ((widget.running || widget.idleAnimate) && !_ticker.isActive) {
      _lastElapsed = Duration.zero;
      _ticker.start();
    }
  }

  Future<void> _loadMesh() async {
    final mesh = widget.svgString != null
        ? RatatoskMesh.fromSvgString(widget.svgString!)
        : await RatatoskMesh.loadFromAsset(widget.assetPath);
    if (mounted) {
      setState(() => _mesh = mesh);
    }
  }

  void _onTick(Duration elapsed) {
    final dt = _lastElapsed == Duration.zero
        ? 0.016
        : (elapsed - _lastElapsed).inMicroseconds / 1e6;
    _lastElapsed = elapsed;
    final clampedDt = dt.clamp(0.0, 0.1);

    final target = widget.running ? 1.0 : 0.0;
    _animState.runBlend +=
        (target - _animState.runBlend) * (1.0 - math.exp(-clampedDt * 9.0));

    if (!widget.running && !widget.idleAnimate && _animState.runBlend < 0.002) {
      _animState.runBlend = 0.0;
      _animState.idlePhase = 0.0;
      _lastElapsed = Duration.zero;
      _animState.notify();
      _ticker.stop();
      return;
    }

    final periodSec = widget.period.inMicroseconds / 1e6;
    if (periodSec > 0) {
      final speedScale = 0.35 + 0.65 * _animState.runBlend;
      _animState.runPhase =
          (_animState.runPhase + (clampedDt / periodSec) * speedScale) % 1.0;
    }
    if (widget.idleAnimate || _animState.runBlend > 0.0) {
      _animState.idlePhase = (_animState.idlePhase + clampedDt / 2.4) % 1.0;
    }
    _animState.notify();
  }

  @override
  void dispose() {
    _ticker.dispose();
    _animState.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final mesh = _mesh;
    if (mesh == null) {
      return SizedBox(width: widget.size, height: widget.size);
    }
    return RepaintBoundary(
      child: SizedBox(
        width: widget.size,
        height: widget.size,
        child: CustomPaint(
          painter: _RatatoskPainter(
            mesh: mesh,
            anim: _animState,
            flipHorizontal: widget.flipHorizontal,
            showShadow: widget.showShadow,
            idleAnimate: widget.idleAnimate,
          ),
        ),
      ),
    );
  }
}

class _RatatoskAnimState extends ChangeNotifier {
  double runPhase = 0.0;
  double idlePhase = 0.0;
  double runBlend = 1.0;

  void notify() => notifyListeners();
}

class _RatatoskPainter extends CustomPainter {
  _RatatoskPainter({
    required this.mesh,
    required this.anim,
    required this.flipHorizontal,
    required this.showShadow,
    required this.idleAnimate,
  }) : super(repaint: anim);

  final RatatoskMesh mesh;
  final _RatatoskAnimState anim;
  final bool flipHorizontal;
  final bool showShadow;
  final bool idleAnimate;

  static double _smoothstep(double edge0, double edge1, double x) {
    final t = ((x - edge0) / (edge1 - edge0)).clamp(0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
  }

  static Offset _rotate(Offset p, Offset pivot, double angle) {
    if (angle == 0.0) return p;
    final c = math.cos(angle);
    final s = math.sin(angle);
    final dx = p.dx - pivot.dx;
    final dy = p.dy - pivot.dy;
    return Offset(
      pivot.dx + dx * c - dy * s,
      pivot.dy + dx * s + dy * c,
    );
  }

  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.scale(size.width / 512.0, size.height / 512.0);
    if (flipHorizontal) {
      canvas.translate(512.0, 0.0);
      canvas.scale(-1.0, 1.0);
    }

    final blend = anim.runBlend;
    final idleWave = math.sin(anim.idlePhase * 2.0 * math.pi);
    final phi = anim.runPhase * 2.0 * math.pi;

    // Facteur de regroupement du corps : 0 = extension aérienne (pose SVG), 1 = bond regroupé
    final gBody = ((1.0 - math.cos(phi)) * 0.5) * blend;
    final bodyPitch =
        (0.085 * math.sin(phi)) * blend + 0.015 * idleWave * (1.0 - blend);
    final bounceY =
        (-12.0 * math.cos(phi) + 4.0 * gBody) * blend +
        2.5 * idleWave * (1.0 - blend);

    if (showShadow) {
      final visibility = idleAnimate ? 1.0 : blend;
      final shadowAlpha = ((0.20 + 0.10 * gBody) * visibility).clamp(0.0, 0.4);
      if (shadowAlpha > 0.005) {
        final shadowScale = 1.0 - 0.22 * math.cos(phi) * blend;
        final shadowPaint = Paint()
          ..color = Color.fromRGBO(0, 0, 0, shadowAlpha)
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 8.0);
        canvas.drawOval(
          Rect.fromCenter(
            center: const Offset(275.0, 458.0),
            width: 240.0 * shadowScale,
            height: 22.0 * shadowScale,
          ),
          shadowPaint,
        );
      }
    }

    final fillPaint = Paint()..style = PaintingStyle.fill;
    // Léger contour de même teinte (comme dans l'Inkscape original) pour éviter les joints d'antialiasing
    final strokePaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 0.45
      ..strokeJoin = StrokeJoin.round;

    final path = Path();

    for (final poly in mesh._polygons) {
      path.reset();
      for (int i = 0; i < poly.points.length; i++) {
        final localPt = _deformPart(
          poly.points[i],
          poly.part,
          anim.runPhase,
          phi,
          gBody,
          bodyPitch,
          idleWave,
          blend,
        );
        final worldPt = _deformSpine(localPt, gBody, bodyPitch, bounceY);
        if (i == 0) {
          path.moveTo(worldPt.dx, worldPt.dy);
        } else {
          path.lineTo(worldPt.dx, worldPt.dy);
        }
      }
      path.close();

      fillPaint.color = poly.color;
      strokePaint.color = poly.color;
      canvas.drawPath(path, fillPaint);
      canvas.drawPath(path, strokePaint);
    }

    canvas.restore();
  }

  /// Déformation locale de chaque membre (les sommets de jonction ont un poids exact de 0.0).
  Offset _deformPart(
    Offset p,
    _BodyPart part,
    double u,
    double phi,
    double gBody,
    double bodyPitch,
    double idleWave,
    double blend,
  ) {
    switch (part) {
      case _BodyPart.nearHindLeg:
        return _deformHindLeg(p, u, phaseOffset: 0.0, blend: blend);
      case _BodyPart.farHindLeg:
        return _deformHindLeg(p, u, phaseOffset: -0.07, blend: blend);
      case _BodyPart.nearFrontLeg:
        return _deformFrontLeg(
          p,
          u,
          phaseOffset: -0.03,
          shoulderPivot: const Offset(368.0, 282.0),
          wristBase: const Offset(428.0, 312.0),
          wristStart: 42.0,
          wristEnd: 68.0,
          blend: blend,
        );
      case _BodyPart.farFrontLeg:
        return _deformFrontLeg(
          p,
          u,
          phaseOffset: 0.05,
          shoulderPivot: const Offset(398.0, 274.0),
          wristBase: const Offset(450.0, 294.0),
          wristStart: 34.0,
          wristEnd: 56.0,
          blend: blend,
        );
      case _BodyPart.tail:
        const tailRoot = Offset(171.0, 278.0);
        final dist = (p - tailRoot).distance;
        final wTail = _smoothstep(24.0, 175.0, dist);
        if (wTail == 0.0) return p;
        final runTail =
            (0.16 * math.sin(phi - dist * 0.014) + 0.11 * gBody) * blend;
        final idleTail =
            0.05 *
            math.sin(anim.idlePhase * 2.0 * math.pi - dist * 0.01) *
            (1.0 - blend);
        return _rotate(p, tailRoot, wTail * (runTail + idleTail));

      case _BodyPart.bodyAndHead:
        // Axe anatomique du cou : isole le crâne (w=1) de la poitrine (w=0)
        final neckProj = (p.dx - 380.0) * 0.60 + (p.dy - 248.0) * (-0.80);
        final wHead = _smoothstep(4.0, 28.0, neckProj);
        if (wHead == 0.0) return p;

        // Contre-rotation de la tête pour stabiliser le regard vers l'avant
        final headAngle =
            -0.72 * bodyPitch + 0.025 * idleWave * (1.0 - blend);
        var out = _rotate(p, const Offset(385.0, 232.0), wHead * headAngle);

        // Léger frémissement aérodynamique des pointes d'oreilles
        if (p.dy < 172.0 && p.dx > 380.0) {
          final wEar = _smoothstep(172.0, 124.0, p.dy);
          final earAngle =
              0.085 * math.sin(phi - 0.9) * blend * wEar;
          out = _rotate(out, const Offset(408.0, 168.0), earAngle);
        }
        return out;
    }
  }

  /// Cinématique à 3 articulations (hanche -> genou -> jarret) de la patte arrière.
  Offset _deformHindLeg(
    Offset p,
    double u, {
    required double phaseOffset,
    required double blend,
  }) {
    // Distance signée depuis la ligne de suture du bassin (s <= 0 sur le bassin)
    final s = (p.dx - 163.3) * (-0.422) + (p.dy - 295.5) * 0.907;
    final wHip = _smoothstep(2.0, 42.0, s);
    if (wHip == 0.0 || blend == 0.0) return p;

    final psi = (u + phaseOffset) * 2.0 * math.pi;
    final g = (1.0 - math.cos(psi)) * 0.5;
    final v = math.sin(psi);

    final hipAngle = (0.06 - 0.62 * g) * blend;
    final kneeAngle = (0.50 * g + 0.08 * v) * blend;
    final ankleAngle = (-0.76 * g + 0.10 * v) * blend;

    const hipPivot = Offset(212.0, 298.0);
    var out = _rotate(p, hipPivot, wHip * hipAngle);

    final wKnee = _smoothstep(44.0, 78.0, s);
    if (wKnee > 0.0) {
      final kneePivot = _rotate(const Offset(200.0, 370.0), hipPivot, hipAngle);
      out = _rotate(out, kneePivot, wKnee * kneeAngle);

      final wAnkle = _smoothstep(76.0, 108.0, s);
      if (wAnkle > 0.0) {
        var anklePivot = _rotate(const Offset(126.0, 366.0), hipPivot, hipAngle);
        anklePivot = _rotate(anklePivot, kneePivot, kneeAngle);
        out = _rotate(out, anklePivot, wAnkle * ankleAngle);
      }
    }
    return out;
  }

  /// Cinématique à 2 articulations (épaule -> poignet) de la patte avant.
  Offset _deformFrontLeg(
    Offset p,
    double u, {
    required double phaseOffset,
    required Offset shoulderPivot,
    required Offset wristBase,
    required double wristStart,
    required double wristEnd,
    required double blend,
  }) {
    // Distance signée depuis la ligne aisselle-poitrail (f <= 17 sur les coutures du torse)
    final f = (p.dx - 323.58) * 0.337 + (p.dy - 293.98) * 0.941;
    final wShoulder = _smoothstep(17.5, 35.0, f);
    if (wShoulder == 0.0 || blend == 0.0) return p;

    final psi = (u + phaseOffset) * 2.0 * math.pi;
    final g = (1.0 - math.cos(psi)) * 0.5;
    final v = math.sin(psi);

    final shoulderAngle = (-0.07 + 0.64 * g) * blend;
    final wristAngle = (-0.05 + 0.48 * g + 0.10 * v) * blend;

    var out = _rotate(p, shoulderPivot, wShoulder * shoulderAngle);

    final wWrist = _smoothstep(wristStart, wristEnd, f);
    if (wWrist > 0.0) {
      final wristPivot = _rotate(wristBase, shoulderPivot, shoulderAngle);
      out = _rotate(out, wristPivot, wWrist * wristAngle);
    }
    return out;
  }

  /// Déformation globale de la colonne vertébrale (voûte dorsale + bascule + rebond).
  Offset _deformSpine(
    Offset p,
    double gBody,
    double bodyPitch,
    double bounceY,
  ) {
    final s = ((p.dx - 163.0) / (380.0 - 163.0)).clamp(0.0, 1.0);
    final archBell = 4.0 * s * (1.0 - s);

    final arched = Offset(
      p.dx - (p.dx - 272.0) * 0.055 * gBody,
      p.dy - 15.0 * archBell * gBody,
    );
    final pitched = _rotate(arched, const Offset(280.0, 275.0), bodyPitch);
    return Offset(pitched.dx, pitched.dy + bounceY);
  }

  @override
  bool shouldRepaint(covariant _RatatoskPainter oldDelegate) {
    return oldDelegate.mesh != mesh ||
        oldDelegate.flipHorizontal != flipHorizontal ||
        oldDelegate.showShadow != showShadow ||
        oldDelegate.idleAnimate != idleAnimate;
  }
}