import 'dart:math' as math;
import 'dart:ui' show lerpDouble;

import 'package:flutter/scheduler.dart';
import 'package:material_ui/material_ui.dart';

import 'globe_data.dart';

/// Pure-code 120 FPS 3D orthographic rotating Earth emblem matching the bold
/// circular ring + chunky rounded continents style:
/// - Rest: Atlantic view (Americas, Greenland, Europe, Africa), 0% CPU/GPU (`Ticker` stopped).
/// - Hover: smooth continuous eastward planetary rotation with graceful deceleration on exit.
/// - Click: accelerates into a decisive spin, locks onto Africa dead-center, swells slightly,
///   then hands off seamlessly into the Continent Silhouette Portal Dive!
class GlobeEmblem extends StatefulWidget {
  const GlobeEmblem({
    super.key,
    required this.size,
    required this.accentColor,
    required this.hovered,
    required this.diving,
    this.onDiveReady,
  });

  final double size;
  final Color accentColor;
  final bool hovered;
  final bool diving;
  final VoidCallback? onDiveReady;

  @override
  State<GlobeEmblem> createState() => _GlobeEmblemState();
}

class _GlobeEmblemState extends State<GlobeEmblem>
    with SingleTickerProviderStateMixin {
  static const double _hoverDegPerSec = 52.0;
  static const double _diveSpinSec = 0.72;

  final _state = GlobeAnimState();
  late final Ticker _ticker;
  Duration _lastTick = Duration.zero;
  bool _finishFired = false;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_onTick);
    _syncTicker();
  }

  @override
  void didUpdateWidget(covariant GlobeEmblem oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.diving && !oldWidget.diving) {
      _state.beginDiveSpin();
      _finishFired = false;
    } else if (!widget.diving && oldWidget.diving) {
      _state.cancelDive();
    }
    _syncTicker();
  }

  void _syncTicker() {
    final needTick =
        widget.hovered ||
        widget.diving ||
        _state.diving ||
        _state.angularVel.abs() > 0.4;
    if (needTick && !_ticker.isActive) {
      _lastTick = Duration.zero;
      _ticker.start();
    }
  }

  void _onTick(Duration elapsed) {
    final dt = _lastTick == Duration.zero
        ? 0.016
        : (elapsed - _lastTick).inMicroseconds / 1e6;
    _lastTick = elapsed;
    final clampedDt = dt.clamp(0.0, 0.05);

    if (_state.diving) {
      _state.diveProgress = (_state.diveProgress + clampedDt / _diveSpinSec)
          .clamp(0.0, 1.0);
      final eased = Curves.easeInOutCubic.transform(_state.diveProgress);
      _state.centerLonDeg = lerpDouble(
        _state.diveStartLonDeg,
        _state.diveTargetLonDeg,
        eased,
      )!;
      _state.centerLatDeg = lerpDouble(
        GlobeWorldData.restCenterLatDeg,
        GlobeWorldData.diveTargetLatDeg,
        eased,
      )!;
      _state.scale = 1.0 + 0.12 * Curves.easeOutCubic.transform(_state.diveProgress);
      _state.notify();

      if (_state.diveProgress >= 1.0) {
        _state.diving = false;
        _state.angularVel = 0.0;
        _ticker.stop();
        if (!_finishFired) {
          _finishFired = true;
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) widget.onDiveReady?.call();
          });
        }
      }
      return;
    }

    final targetVel = widget.hovered ? _hoverDegPerSec : 0.0;
    _state.angularVel +=
        (targetVel - _state.angularVel) * (1.0 - math.exp(-clampedDt * 7.5));
    _state.centerLonDeg = (_state.centerLonDeg - _state.angularVel * clampedDt) % 360.0;
    _state.centerLatDeg +=
        (GlobeWorldData.restCenterLatDeg - _state.centerLatDeg) *
        (1.0 - math.exp(-clampedDt * 8.0));
    _state.scale += (1.0 - _state.scale) * (1.0 - math.exp(-clampedDt * 10.0));

    if (!widget.hovered &&
        _state.angularVel.abs() < 0.4 &&
        (_state.centerLatDeg - GlobeWorldData.restCenterLatDeg).abs() < 0.05 &&
        (_state.scale - 1.0).abs() < 0.002) {
      _state.angularVel = 0.0;
      _state.centerLatDeg = GlobeWorldData.restCenterLatDeg;
      _state.scale = 1.0;
      _state.notify();
      _ticker.stop();
      return;
    }
    _state.notify();
  }

  @override
  void dispose() {
    _ticker.dispose();
    _state.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return RepaintBoundary(
      child: SizedBox(
        width: widget.size,
        height: widget.size,
        child: CustomPaint(
          painter: GlobePainter(
            accentColor: widget.accentColor,
            anim: _state,
          ),
        ),
      ),
    );
  }
}

class GlobeAnimState extends ChangeNotifier {
  double centerLonDeg = GlobeWorldData.restCenterLonDeg;
  double centerLatDeg = GlobeWorldData.restCenterLatDeg;
  double angularVel = 0.0;
  double scale = 1.0;

  bool diving = false;
  double diveProgress = 0.0;
  double diveStartLonDeg = GlobeWorldData.restCenterLonDeg;
  double diveTargetLonDeg = GlobeWorldData.diveTargetLonDeg;

  void beginDiveSpin() {
    diving = true;
    diveProgress = 0.0;
    diveStartLonDeg = centerLonDeg;
    // Always spin smoothly eastward by ~1 full turn and land dead-center on Africa!
    final rawDelta = (GlobeWorldData.diveTargetLonDeg - centerLonDeg) % 360.0;
    final eastwardDelta = rawDelta > 0 ? rawDelta - 360.0 : rawDelta;
    diveTargetLonDeg = centerLonDeg + eastwardDelta - 360.0;
  }

  void cancelDive() {
    diving = false;
    diveProgress = 0.0;
    centerLonDeg = GlobeWorldData.diveTargetLonDeg;
    centerLatDeg = GlobeWorldData.diveTargetLatDeg;
    scale = 1.0;
    angularVel = 0.0;
    notifyListeners();
  }

  void notify() => notifyListeners();
}

/// Shared painter for both the interactive card emblem AND the zooming portal globe.
class GlobePainter extends CustomPainter {
  GlobePainter({
    required this.accentColor,
    required GlobeAnimState anim,
  }) : _anim = anim,
       centerLonDeg = null,
       centerLatDeg = null,
       scale = 1.0,
       omitContinentId = null,
       super(repaint: anim);

  const GlobePainter.fixed({
    required this.accentColor,
    required double this.centerLonDeg,
    double this.centerLatDeg = GlobeWorldData.diveTargetLatDeg,
    this.scale = 1.0,
    this.omitContinentId,
  }) : _anim = null;

  final Color accentColor;
  final GlobeAnimState? _anim;
  final double? centerLonDeg;
  final double? centerLatDeg;
  final double scale;
  final String? omitContinentId;

  @override
  void paint(Canvas canvas, Size size) {
    final lon = _anim?.centerLonDeg ?? centerLonDeg ?? GlobeWorldData.restCenterLonDeg;
    final lat = _anim?.centerLatDeg ?? centerLatDeg ?? GlobeWorldData.restCenterLatDeg;
    final s = _anim?.scale ?? scale;

    final center = Offset(size.width * 0.5, size.height * 0.5);
    final outerRadius = (size.shortestSide * 0.44) * s;
    final ringStroke = outerRadius * 0.145;
    final innerRadius = outerRadius - ringStroke * 0.45;

    final continentPaint = Paint()
      ..color = accentColor
      ..style = PaintingStyle.fill
      ..isAntiAlias = true;

    // 1. Clip continents inside the bold globe rim (with slight axial tilt)
    canvas.save();
    canvas.clipPath(
      Path()..addOval(Rect.fromCircle(center: center, radius: innerRadius)),
    );
    canvas.translate(center.dx, center.dy);
    canvas.rotate(GlobeWorldData.axialTiltRad);
    canvas.translate(-center.dx, -center.dy);

    for (final c in GlobeWorldData.continents) {
      if (c.id == omitContinentId) continue;
      final path = GlobeWorldData.buildContinentPath(
        c,
        centerLonDeg: lon,
        centerLatDeg: lat,
        center: center,
        radius: innerRadius * 1.02,
      );
      if (path != null) {
        canvas.drawPath(path, continentPaint);
      }
    }
    canvas.restore();

    // 2. Bold circular planet ring (matching the uploaded Flow globe icon!)
    final ringPaint = Paint()
      ..color = accentColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = ringStroke
      ..isAntiAlias = true;
    canvas.drawCircle(center, outerRadius - ringStroke * 0.5, ringPaint);
  }

  @override
  bool shouldRepaint(covariant GlobePainter oldDelegate) {
    return oldDelegate.accentColor != accentColor ||
        oldDelegate.centerLonDeg != centerLonDeg ||
        oldDelegate.centerLatDeg != centerLatDeg ||
        oldDelegate.scale != scale ||
        oldDelegate.omitContinentId != omitContinentId;
  }
}
