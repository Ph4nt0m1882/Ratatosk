import 'dart:math' as math;
import 'dart:ui' show lerpDouble;

import 'package:flutter/scheduler.dart';
import 'package:material_ui/material_ui.dart';

import '../../../design_system/design_system.dart';

/// Pure-code 120 FPS procedural animator for the flat vector Gamepad emblem (`8 KB` asset):
/// - Hover: playful left-right-left-right parabolic hops with tilt & soft landing squash.
/// - Click: iconic 5-beat Mario Ground Pound (crouch -> high leap -> mid-air 360° spin +
///   hang pause -> rocket downward slam with comic speed lines -> impact shockwave)
///   handing off seamlessly at (0, 0, scale 1.0) into the D-pad Cross Portal Zoom.
/// - Rest: automatically stops its `Ticker` (0% CPU/GPU usage).
class GamepadEmblem extends StatefulWidget {
  const GamepadEmblem({
    super.key,
    required this.assetPath,
    required this.size,
    required this.accentColor,
    required this.hovered,
    required this.groundPounding,
    this.onGroundPoundFinished,
  });

  final String assetPath;
  final double size;
  final Color accentColor;
  final bool hovered;
  final bool groundPounding;
  final VoidCallback? onGroundPoundFinished;

  @override
  State<GamepadEmblem> createState() => _GamepadEmblemState();
}

class _GamepadEmblemState extends State<GamepadEmblem>
    with SingleTickerProviderStateMixin {
  static const double _hoverCycleSec = 1.08;
  static const double _groundPoundSec = 0.88;

  final _state = _GamepadAnimState();
  late final Ticker _ticker;
  Duration _lastTick = Duration.zero;
  DsVectorAnimData? _data;
  bool _finishFired = false;

  @override
  void initState() {
    super.initState();
    _data = DsVectorAnimData.peekCached(widget.assetPath);
    if (_data == null) _load();
    _ticker = createTicker(_onTick);
    _syncTicker();
  }

  @override
  void didUpdateWidget(covariant GamepadEmblem oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.assetPath != widget.assetPath) {
      _data = DsVectorAnimData.peekCached(widget.assetPath);
      if (_data == null) _load();
    }
    if (widget.groundPounding && !oldWidget.groundPounding) {
      // Capture current hover pose so the Mario Ground Pound launches seamlessly with zero pop
      _state.captureStartFromCurrentPose();
      _state.poundProgress = 0.0;
      _state.pounding = true;
      _finishFired = false;
    } else if (!widget.groundPounding && oldWidget.groundPounding) {
      _state.pounding = false;
      _state.poundProgress = 0.0;
      _state.hoverBlend = widget.hovered ? 1.0 : 0.0;
    }
    _syncTicker();
  }

  Future<void> _load() async {
    final loaded = await DsVectorAnimData.loadFromAsset(widget.assetPath);
    if (!mounted) return;
    setState(() => _data = loaded);
  }

  void _syncTicker() {
    final needTick =
        widget.hovered ||
        widget.groundPounding ||
        _state.hoverBlend > 0.002 ||
        _state.pounding;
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

    if (_state.pounding) {
      _state.poundProgress = (_state.poundProgress + clampedDt / _groundPoundSec)
          .clamp(0.0, 1.0);
      _state.hoverBlend = 0.0;
      _state.notify();

      if (_state.poundProgress >= 1.0) {
        _state.pounding = false;
        _state.poundProgress = 0.0;
        _ticker.stop();
        if (!_finishFired) {
          _finishFired = true;
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) widget.onGroundPoundFinished?.call();
          });
        }
      }
      return;
    }

    // Smooth hover hop blend (exp damping -> graceful landing when mouse exits)
    final targetBlend = widget.hovered ? 1.0 : 0.0;
    _state.hoverBlend +=
        (targetBlend - _state.hoverBlend) * (1.0 - math.exp(-clampedDt * 11.0));
    _state.hoverPhase = (_state.hoverPhase + clampedDt / _hoverCycleSec) % 1.0;

    if (!widget.hovered && _state.hoverBlend < 0.003) {
      _state.hoverBlend = 0.0;
      _state.hoverPhase = 0.0;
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
    final data = _data;
    if (data == null) {
      return SizedBox(width: widget.size, height: widget.size);
    }
    final spec = context.ds;
    final palette = DsLowPolyPalette.fromAccent(
      widget.accentColor,
      isDark: spec.isDark,
    );

    return RepaintBoundary(
      child: SizedBox(
        width: widget.size,
        height: widget.size,
        child: CustomPaint(
          painter: _GamepadPainter(
            data: data,
            palette: palette,
            accentColor: widget.accentColor,
            anim: _state,
          ),
        ),
      ),
    );
  }
}

class _GamepadPose {
  const _GamepadPose({
    this.dx = 0.0,
    this.dy = 0.0,
    this.rot = 0.0,
    this.sx = 1.0,
    this.sy = 1.0,
    this.speedLines = 0.0,
    this.impactRing = 0.0,
  });

  final double dx;
  final double dy;
  final double rot;
  final double sx;
  final double sy;
  final double speedLines;
  final double impactRing;
}

class _GamepadAnimState extends ChangeNotifier {
  double hoverPhase = 0.0;
  double hoverBlend = 0.0;
  bool pounding = false;
  double poundProgress = 0.0;

  double _startDx = 0.0;
  double _startDy = 0.0;
  double _startRot = 0.0;

  void captureStartFromCurrentPose() {
    final p = _evalHover(hoverPhase, hoverBlend);
    _startDx = p.dx;
    _startDy = p.dy;
    _startRot = p.rot;
  }

  _GamepadPose evaluate() {
    if (pounding) return _evalGroundPound(poundProgress);
    return _evalHover(hoverPhase, hoverBlend);
  }

  /// Playful left -> right -> left -> right parabolic hop with squash & tilt.
  static _GamepadPose _evalHover(double phase, double blend) {
    if (blend <= 0.0001) return const _GamepadPose();

    final goingRight = phase >= 0.5;
    final u = (phase % 0.5) * 2.0; // 0..1 within each single hop
    final dir = goingRight ? 1.0 : -1.0;

    // Parabolic bounce arc: 0 at ground, 1 at apex
    final arc = math.sin(u * math.pi);
    final dy = -11.5 * arc * blend;
    // Sway gently left on hop 1, right on hop 2
    final dx = dir * 6.5 * math.sin(u * math.pi) * blend;
    final rot = dir * 0.14 * math.sin(u * math.pi) * blend;

    // Subtle squash near takeoff/landing, slight stretch mid-air
    final landPulse = math.pow(1.0 - arc, 4).toDouble();
    final sx = 1.0 + (0.065 * landPulse - 0.03 * arc) * blend;
    final sy = 1.0 + (-0.065 * landPulse + 0.04 * arc) * blend;

    return _GamepadPose(dx: dx, dy: dy, rot: rot, sx: sx, sy: sy);
  }

  /// Iconic 5-beat Mario Ground Pound (Saut Rodéo):
  /// 1. [0.00..0.11] Anticipation crouch & center
  /// 2. [0.11..0.36] High leap up to apex
  /// 3. [0.36..0.66] Mid-air suspension + crisp 360° spin
  /// 4. [0.66..0.73] Iconic Mario mid-air lock-in pause
  /// 5. [0.73..0.87] Rocket vertical slam downward + comic speed lines
  /// 6. [0.87..1.00] Ground impact squash + expanding shockwave ring -> settle to rest
  _GamepadPose _evalGroundPound(double t) {
    const apexY = -40.0;

    if (t < 0.11) {
      final u = Curves.easeOut.transform(t / 0.11);
      return _GamepadPose(
        dx: lerpDouble(_startDx, 0.0, u)!,
        dy: lerpDouble(_startDy, 4.5, u)!,
        rot: lerpDouble(_startRot, 0.0, u)!,
        sx: lerpDouble(1.0, 1.18, u)!,
        sy: lerpDouble(1.0, 0.78, u)!,
      );
    }

    if (t < 0.36) {
      final u = Curves.easeOutCubic.transform((t - 0.11) / 0.25);
      final stretch = math.sin(u * math.pi);
      return _GamepadPose(
        dy: lerpDouble(4.5, apexY, u)!,
        sx: 1.0 - 0.10 * stretch,
        sy: 1.0 + 0.13 * stretch,
      );
    }

    if (t < 0.66) {
      // Mid-air freeze + crisp 360° Mario somersault spin
      final u = Curves.easeInOutCubic.transform((t - 0.36) / 0.30);
      final pop = math.sin(u * math.pi) * 0.09;
      return _GamepadPose(
        dy: apexY - math.sin(u * math.pi) * 3.0,
        rot: -2.0 * math.pi * u,
        sx: 1.0 + pop,
        sy: 1.0 + pop,
      );
    }

    if (t < 0.73) {
      // Classic Mario hang-pause upright right before the downward slam!
      final u = (t - 0.66) / 0.07;
      return _GamepadPose(
        dy: apexY,
        sx: lerpDouble(1.0, 1.07, u)!,
        sy: lerpDouble(1.0, 0.93, u)!,
      );
    }

    if (t < 0.87) {
      // High-velocity vertical ground-pound slam with speed lines
      final u = Curves.easeInQuart.transform((t - 0.73) / 0.14);
      return _GamepadPose(
        dy: lerpDouble(apexY, 5.5, u)!,
        sx: lerpDouble(1.05, 0.86, u)!,
        sy: lerpDouble(0.95, 1.19, u)!,
        speedLines: (0.35 + 0.65 * u).clamp(0.0, 1.0),
      );
    }

    // Impact squash + shockwave ring settling cleanly back to (0, 0, scale 1.0)
    final u = (t - 0.87) / 0.13;
    final damp = math.exp(-u * 4.5) * math.cos(u * math.pi * 1.5);
    return _GamepadPose(
      dy: lerpDouble(5.5, 0.0, Curves.easeOut.transform(u))!,
      sx: 1.0 + 0.24 * damp,
      sy: 1.0 - 0.22 * damp,
      speedLines: (1.0 - u * 2.5).clamp(0.0, 1.0),
      impactRing: u,
    );
  }

  void notify() => notifyListeners();
}

class _GamepadPainter extends CustomPainter {
  _GamepadPainter({
    required this.data,
    required this.palette,
    required this.accentColor,
    required this.anim,
  }) : super(repaint: anim);

  final DsVectorAnimData data;
  final DsLowPolyPalette palette;
  final Color accentColor;
  final _GamepadAnimState anim;

  @override
  void paint(Canvas canvas, Size size) {
    final pose = anim.evaluate();
    final cx = size.width * 0.5;
    final cy = size.height * 0.5;
    final unit = size.shortestSide / 54.0;

    // 1. Comic vertical speed lines during the downward Ground-Pound slam
    if (pose.speedLines > 0.01) {
      final linePaint = Paint()
        ..color = accentColor.withValues(alpha: 0.68 * pose.speedLines)
        ..strokeWidth = 1.8 * unit
        ..strokeCap = StrokeCap.round;

      const xOffsets = [-16.0, -5.5, 6.5, 16.5];
      const lengths = [18.0, 26.0, 23.0, 16.0];
      for (var i = 0; i < xOffsets.length; i++) {
        final x = cx + xOffsets[i] * unit;
        final bottom = cy + (pose.dy - 14.0) * unit;
        final top = bottom - lengths[i] * unit * (0.6 + 0.4 * pose.speedLines);
        canvas.drawLine(Offset(x, top), Offset(x, bottom), linePaint);
      }
    }

    // 2. Ground impact shockwave ring when the slam lands
    if (pose.impactRing > 0.0 && pose.impactRing < 1.0) {
      final r = pose.impactRing;
      final alpha = (1.0 - r).clamp(0.0, 1.0);
      final ringPaint = Paint()
        ..color = accentColor.withValues(alpha: 0.55 * alpha)
        ..style = PaintingStyle.stroke
        ..strokeWidth = (2.2 * (1.0 - r * 0.6)) * unit;
      final rx = (14.0 + 22.0 * Curves.easeOut.transform(r)) * unit;
      final ry = (3.5 + 4.5 * Curves.easeOut.transform(r)) * unit;
      canvas.drawOval(
        Rect.fromCenter(
          center: Offset(cx, size.height * 0.84),
          width: rx * 2,
          height: ry * 2,
        ),
        ringPaint,
      );
    }

    // 3. Transformed vector silhouette (zero clipping, crisp at any DPI)
    canvas.save();
    canvas.translate(cx + pose.dx * unit, cy + pose.dy * unit);
    canvas.rotate(pose.rot);
    canvas.scale(pose.sx, pose.sy);
    canvas.translate(-cx, -cy);

    final vecScale = size.shortestSide / data.viewBox;
    canvas.scale(vecScale, vecScale);
    data.paintFrame(canvas, frameIndex: 0, palette: palette);
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _GamepadPainter oldDelegate) {
    return oldDelegate.data != data ||
        oldDelegate.palette != palette ||
        oldDelegate.accentColor != accentColor;
  }
}
