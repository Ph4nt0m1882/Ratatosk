import 'dart:math' as math;
import 'dart:ui' show lerpDouble;

import 'package:flutter/scheduler.dart';
import 'package:material_ui/material_ui.dart';

/// Pure-code 120 FPS artist brush emblem modeled directly on the Flow brush icon
/// (tapered rounded handle + separated ferrule + curved flame bristle tip):
/// - Rest: crisp diagonal brush, 0% CPU/GPU (`Ticker` stopped).
/// - Hover: gentle figure-S sketching wrist motion with flexing bristles + delicate fading ink trail.
/// - Click: quick dip & flourish wind-up (~260ms) -> launches the full-screen giant
///   Brush Paint-Sweep transition revealing `Imaginer un dessin` behind every stroke!
class BrushEmblem extends StatefulWidget {
  const BrushEmblem({
    super.key,
    required this.size,
    required this.accentColor,
    required this.hovered,
    required this.paintingToReveal,
    this.onPaintReady,
  });

  final double size;
  final Color accentColor;
  final bool hovered;
  final bool paintingToReveal;
  final VoidCallback? onPaintReady;

  @override
  State<BrushEmblem> createState() => _BrushEmblemState();
}

class _BrushEmblemState extends State<BrushEmblem>
    with SingleTickerProviderStateMixin {
  static const double _hoverCycleSec = 1.45;
  static const double _windUpSec = 0.28;

  final _state = BrushAnimState();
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
  void didUpdateWidget(covariant BrushEmblem oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.paintingToReveal && !oldWidget.paintingToReveal) {
      _state.beginWindUp();
      _finishFired = false;
    } else if (!widget.paintingToReveal && oldWidget.paintingToReveal) {
      _state.cancelWindUp();
    }
    _syncTicker();
  }

  void _syncTicker() {
    final needTick =
        widget.hovered ||
        widget.paintingToReveal ||
        _state.windingUp ||
        _state.hoverBlend > 0.002;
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

    if (_state.windingUp) {
      _state.windUpProgress = (_state.windUpProgress + clampedDt / _windUpSec)
          .clamp(0.0, 1.0);
      _state.hoverBlend = 0.0;
      _state.notify();

      if (_state.windUpProgress >= 1.0) {
        _state.windingUp = false;
        _state.windUpProgress = 0.0;
        _ticker.stop();
        if (!_finishFired) {
          _finishFired = true;
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) widget.onPaintReady?.call();
          });
        }
      }
      return;
    }

    final target = widget.hovered ? 1.0 : 0.0;
    _state.hoverBlend +=
        (target - _state.hoverBlend) * (1.0 - math.exp(-clampedDt * 9.0));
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
    return RepaintBoundary(
      child: SizedBox(
        width: widget.size,
        height: widget.size,
        child: CustomPaint(
          painter: BrushPainter(
            accentColor: widget.accentColor,
            anim: _state,
          ),
        ),
      ),
    );
  }
}

class BrushAnimState extends ChangeNotifier {
  double hoverPhase = 0.0;
  double hoverBlend = 0.0;
  bool windingUp = false;
  double windUpProgress = 0.0;

  void beginWindUp() {
    windingUp = true;
    windUpProgress = 0.0;
  }

  void cancelWindUp() {
    windingUp = false;
    windUpProgress = 0.0;
    notifyListeners();
  }

  void notify() => notifyListeners();
}

/// Reusable procedural brush vector painter matching the 3-part Flow brush icon
/// (tapered handle + clean ferrule + flexible S-curve flame bristles).
/// Used both on the `Imaginer un dessin` card AND scaled up during the screen-paint sweep!
class BrushPainter extends CustomPainter {
  BrushPainter({
    required this.accentColor,
    required BrushAnimState anim,
  }) : _anim = anim,
       fixedBristleBend = 0.0,
       fixedAngleRad = 0.0,
       super(repaint: anim);

  const BrushPainter.fixed({
    required this.accentColor,
    this.fixedBristleBend = 0.0,
    this.fixedAngleRad = 0.0,
  }) : _anim = null;

  final Color accentColor;
  final BrushAnimState? _anim;
  final double fixedBristleBend;
  final double fixedAngleRad;

  /// Normalized bristle tip position in local brush coordinates `(0..1, 0..1)` when unrotated.
  static const Offset restTipNormalized = Offset(0.32, 0.85);

  /// Draws the 3-piece Flow artist brush centered inside `size` with flexible bristles
  /// (`bristleBend` in `[-1.0 .. 1.0]`).
  static void paintBrushShape(
    Canvas canvas,
    Size size, {
    required Color color,
    double bristleBend = 0.0,
  }) {
    final s = size.shortestSide;
    final paint = Paint()
      ..color = color
      ..style = PaintingStyle.fill
      ..isAntiAlias = true;

    // Draw upright around local axis (0,0) = center, then tilt +24° to match Flow brush!
    canvas.save();
    canvas.translate(size.width * 0.5, size.height * 0.5);
    canvas.rotate(0.42); // ~24° natural diagonal artist hold

    // 1. Tapered handle (top: -0.44*s -> ferrule top: +0.02*s)
    final handle = Path()
      ..moveTo(-0.024 * s, -0.41 * s)
      ..quadraticBezierTo(0.0, -0.465 * s, 0.024 * s, -0.41 * s)
      ..cubicTo(
        0.044 * s, -0.26 * s,
        0.056 * s, -0.10 * s,
        0.052 * s, 0.02 * s,
      )
      ..lineTo(-0.052 * s, 0.02 * s)
      ..cubicTo(
        -0.056 * s, -0.10 * s,
        -0.044 * s, -0.26 * s,
        -0.024 * s, -0.41 * s,
      )
      ..close();
    canvas.drawPath(handle, paint);

    // 2. Crisp separated ferrule (gap above at 0.02..0.048, gap below at 0.175..0.205)
    final ferrule = Path()
      ..moveTo(-0.050 * s, 0.048 * s)
      ..lineTo(0.050 * s, 0.048 * s)
      ..lineTo(0.038 * s, 0.175 * s)
      ..lineTo(-0.038 * s, 0.175 * s)
      ..close();
    canvas.drawPath(ferrule, paint);

    // 3. Flame / teardrop artist bristle tuft with dynamic drag-flex (`bristleBend`)
    final bend = bristleBend.clamp(-1.0, 1.0);
    final tipShiftX = (-0.068 + bend * 0.075) * s;
    final tipY = 0.425 * s;

    final bristles = Path()
      ..moveTo(-0.036 * s, 0.205 * s)
      ..lineTo(0.036 * s, 0.205 * s)
      ..cubicTo(
        (0.095 + bend * 0.025) * s, 0.265 * s,
        (0.070 + bend * 0.055) * s, 0.375 * s,
        tipShiftX, tipY,
      )
      ..cubicTo(
        (-0.038 + bend * 0.045) * s, 0.370 * s,
        (-0.092 + bend * 0.02) * s, 0.275 * s,
        -0.036 * s, 0.205 * s,
      )
      ..close();
    canvas.drawPath(bristles, paint);

    canvas.restore();
  }

  @override
  void paint(Canvas canvas, Size size) {
    final s = size.shortestSide;
    final anim = _anim;

    if (anim == null) {
      canvas.save();
      if (fixedAngleRad != 0.0) {
        canvas.translate(size.width * 0.5, size.height * 0.5);
        canvas.rotate(fixedAngleRad);
        canvas.translate(-size.width * 0.5, -size.height * 0.5);
      }
      paintBrushShape(
        canvas,
        size,
        color: accentColor,
        bristleBend: fixedBristleBend,
      );
      canvas.restore();
      return;
    }

    var dx = 0.0;
    var dy = 0.0;
    var wristRot = 0.0;
    var bristleBend = 0.0;
    var scale = 1.0;

    if (anim.windingUp) {
      final t = anim.windUpProgress;
      final dip = math.sin(t * math.pi);
      dx = -0.06 * s * dip;
      dy = 0.05 * s * dip - 0.08 * s * Curves.easeOut.transform(t);
      wristRot = -0.22 * dip + 0.15 * t;
      bristleBend = 0.65 * dip;
      scale = lerpDouble(1.0, 1.24, Curves.easeOutCubic.transform(t))!;
    } else if (anim.hoverBlend > 0.001) {
      final phi = anim.hoverPhase * 2.0 * math.pi;
      final b = anim.hoverBlend;
      // Gentle sketching figure-S motion + trailing calligraphy stroke
      dx = math.sin(phi) * 0.14 * s * b;
      dy = math.sin(phi * 2.0) * 0.055 * s * b;
      wristRot = -math.cos(phi) * 0.20 * b;
      bristleBend = -math.cos(phi) * 0.72 * b;

      // Delicate fading mini ink ribbon following the tip while hovering!
      _drawHoverRibbon(canvas, size, phi, b);
    }

    canvas.save();
    canvas.translate(size.width * 0.5 + dx, size.height * 0.5 + dy);
    canvas.rotate(wristRot);
    canvas.scale(scale, scale);
    canvas.translate(-size.width * 0.5, -size.height * 0.5);
    paintBrushShape(
      canvas,
      size,
      color: accentColor,
      bristleBend: bristleBend,
    );
    canvas.restore();
  }

  void _drawHoverRibbon(Canvas canvas, Size size, double phi, double blend) {
    final s = size.shortestSide;
    final baseX = size.width * restTipNormalized.dx;
    final baseY = size.height * restTipNormalized.dy;
    const steps = 14;
    for (var i = 1; i <= steps; i++) {
      final t0 = (i - 1) / steps;
      final t1 = i / steps;
      final a0 = phi - (1.0 - t0) * 1.45;
      final a1 = phi - (1.0 - t1) * 1.45;
      final p0 = Offset(
        baseX + math.sin(a0) * 0.14 * s * blend,
        baseY + math.sin(a0 * 2.0) * 0.055 * s * blend,
      );
      final p1 = Offset(
        baseX + math.sin(a1) * 0.14 * s * blend,
        baseY + math.sin(a1 * 2.0) * 0.055 * s * blend,
      );
      final alpha = (t1 * t1 * 0.55 * blend).clamp(0.0, 0.55);
      final w = (1.2 + 2.4 * t1) * (s / 54.0);
      canvas.drawLine(
        p0,
        p1,
        Paint()
          ..color = accentColor.withValues(alpha: alpha)
          ..strokeWidth = w
          ..strokeCap = StrokeCap.round,
      );
    }
  }

  @override
  bool shouldRepaint(covariant BrushPainter oldDelegate) {
    return oldDelegate.accentColor != accentColor ||
        oldDelegate.fixedBristleBend != fixedBristleBend ||
        oldDelegate.fixedAngleRad != fixedAngleRad;
  }
}
