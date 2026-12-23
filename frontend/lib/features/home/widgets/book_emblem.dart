import 'dart:math' as math;
import 'dart:ui' show lerpDouble;

import 'package:flutter/scheduler.dart';
import 'package:material_ui/material_ui.dart';

import '../../../design_system/design_system.dart';

/// Pure-code 120 FPS open-book emblem modeled directly on the bold Flow book icon
/// (bold cover + bottom spine nub + stacked right page edges + curved text lines):
/// - Rest: crisp open book, 0% CPU/GPU (`Ticker` stopped).
/// - Hover: continuous smooth 2.5D right-to-left page turns (curved arched page + turning text).
/// - Click: rapid 2-page flip + subtle swell -> hands off seamlessly into the
///   Open-Page Portal Zoom revealing `Apprendre & Rédiger` directly inside the page!
class BookEmblem extends StatefulWidget {
  const BookEmblem({
    super.key,
    required this.size,
    required this.accentColor,
    required this.hovered,
    required this.flippingToDive,
    this.onDiveReady,
  });

  final double size;
  final Color accentColor;
  final bool hovered;
  final bool flippingToDive;
  final VoidCallback? onDiveReady;

  @override
  State<BookEmblem> createState() => _BookEmblemState();
}

class _BookEmblemState extends State<BookEmblem>
    with SingleTickerProviderStateMixin {
  static const double _hoverFlipCycleSec = 1.05;
  static const double _clickRapidFlipSec = 0.62;

  final _state = BookAnimState();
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
  void didUpdateWidget(covariant BookEmblem oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.flippingToDive && !oldWidget.flippingToDive) {
      _state.beginDiveFlips();
      _finishFired = false;
    } else if (!widget.flippingToDive && oldWidget.flippingToDive) {
      _state.cancelDive();
    }
    _syncTicker();
  }

  void _syncTicker() {
    final needTick =
        widget.hovered ||
        widget.flippingToDive ||
        _state.diving ||
        _state.flipPhase > 0.002;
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
      _state.diveProgress = (_state.diveProgress + clampedDt / _clickRapidFlipSec)
          .clamp(0.0, 1.0);
      // 2 brisk page turns (0..2 -> wrapped to 0..1 per page) while swelling toward the page
      final rawTurns = Curves.easeInOutCubic.transform(_state.diveProgress) * 2.0;
      _state.flipPhase = rawTurns >= 2.0 ? 0.0 : (rawTurns % 1.0);
      _state.scale =
          1.0 + 0.12 * Curves.easeOutCubic.transform(_state.diveProgress);
      _state.notify();

      if (_state.diveProgress >= 1.0) {
        _state.diving = false;
        _state.flipPhase = 0.0;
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

    if (widget.hovered) {
      _state.flipPhase = (_state.flipPhase + clampedDt / _hoverFlipCycleSec) % 1.0;
      _state.scale += (1.0 - _state.scale) * (1.0 - math.exp(-clampedDt * 10.0));
      _state.notify();
      return;
    }

    // Mouse left mid-turn: smoothly finish laying the current page down and stop Ticker
    if (_state.flipPhase > 0.002) {
      final step = clampedDt / (_hoverFlipCycleSec * 0.55);
      if (_state.flipPhase >= 0.45) {
        _state.flipPhase = (_state.flipPhase + step);
        if (_state.flipPhase >= 1.0) _state.flipPhase = 0.0;
      } else {
        _state.flipPhase = math.max(0.0, _state.flipPhase - step);
      }
    }
    _state.scale += (1.0 - _state.scale) * (1.0 - math.exp(-clampedDt * 10.0));
    _state.notify();

    if (_state.flipPhase <= 0.002 && (_state.scale - 1.0).abs() < 0.002) {
      _state.flipPhase = 0.0;
      _state.scale = 1.0;
      _state.notify();
      _ticker.stop();
    }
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
          painter: BookPainter(
            accentColor: widget.accentColor,
            pageFillColor: context.ds.backgroundColor,
            anim: _state,
          ),
        ),
      ),
    );
  }
}

class BookAnimState extends ChangeNotifier {
  double flipPhase = 0.0;
  double scale = 1.0;
  bool diving = false;
  double diveProgress = 0.0;

  void beginDiveFlips() {
    diving = true;
    diveProgress = 0.0;
    flipPhase = 0.0;
  }

  void cancelDive() {
    diving = false;
    diveProgress = 0.0;
    flipPhase = 0.0;
    scale = 1.0;
    notifyListeners();
  }

  void notify() => notifyListeners();
}

/// Shared geometric painter for the open book card emblem AND the zooming portal book.
class BookPainter extends CustomPainter {
  BookPainter({
    required this.accentColor,
    required this.pageFillColor,
    required BookAnimState anim,
  }) : _anim = anim,
       fixedScale = 1.0,
       omitRightPageContent = false,
       super(repaint: anim);

  const BookPainter.fixed({
    required this.accentColor,
    required this.pageFillColor,
    this.fixedScale = 1.0,
    this.omitRightPageContent = false,
  }) : _anim = null;

  final Color accentColor;
  final Color pageFillColor;
  final BookAnimState? _anim;
  final double fixedScale;
  final bool omitRightPageContent;

  /// Builds the exact arched right-page silhouette used as the portal window on click.
  static Path buildRightPagePortalPath(Size size) {
    final w = size.width;
    final h = size.height;
    final cx = w * 0.5;
    final topSpineY = h * 0.27;
    final botSpineY = h * 0.77;
    final rightEdgeX = w * 0.84;
    final topOuterY = h * 0.20;
    final botOuterY = h * 0.69;

    return Path()
      ..moveTo(cx, topSpineY)
      ..quadraticBezierTo(w * 0.65, h * 0.16, rightEdgeX, topOuterY)
      ..lineTo(rightEdgeX, botOuterY)
      ..quadraticBezierTo(w * 0.66, h * 0.66, cx, botSpineY)
      ..close();
  }

  @override
  void paint(Canvas canvas, Size size) {
    final phase = _anim?.flipPhase ?? 0.0;
    final s = _anim?.scale ?? fixedScale;

    final w = size.width;
    final h = size.height;
    final cx = w * 0.5;
    final cy = h * 0.5;

    canvas.save();
    if ((s - 1.0).abs() > 0.0005) {
      canvas.translate(cx, cy);
      canvas.scale(s, s);
      canvas.translate(-cx, -cy);
    }

    final strokeW = (size.shortestSide * 0.056).clamp(1.6, 5.0);
    final lineStrokeW = (strokeW * 0.78).clamp(1.2, 4.0);

    final outlinePaint = Paint()
      ..color = accentColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = strokeW
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round
      ..isAntiAlias = true;

    final linePaint = Paint()
      ..color = accentColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = lineStrokeW
      ..strokeCap = StrokeCap.round
      ..isAntiAlias = true;

    final fillAccent = Paint()
      ..color = accentColor
      ..style = PaintingStyle.fill
      ..isAntiAlias = true;

    final pageBgPaint = Paint()
      ..color = pageFillColor
      ..style = PaintingStyle.fill
      ..isAntiAlias = true;

    final topSpineY = h * 0.27;
    final botSpineY = h * 0.77;
    final leftPageX = w * 0.16;
    final rightPageX = w * 0.84;
    final topOuterY = h * 0.20;
    final botOuterY = h * 0.69;

    // 1. Bold outer hard cover + bottom spine binding nub (exact match to Flow book!)
    final coverPath = Path()
      ..moveTo(w * 0.145, h * 0.26)
      ..lineTo(w * 0.095, h * 0.26)
      ..lineTo(w * 0.095, h * 0.79)
      ..lineTo(cx - w * 0.045, h * 0.79)
      ..quadraticBezierTo(cx, h * 0.82, cx + w * 0.045, h * 0.79)
      ..lineTo(w * 0.905, h * 0.79)
      ..lineTo(w * 0.905, h * 0.26)
      ..lineTo(w * 0.855, h * 0.26);
    canvas.drawPath(coverPath, outlinePaint);

    // Little solid spine clasp at bottom center
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromCenter(
          center: Offset(cx, h * 0.805),
          width: w * 0.12,
          height: strokeW * 1.45,
        ),
        Radius.circular(strokeW),
      ),
      fillAccent,
    );

    // 2. Stacked right-hand page layers (classic book thickness fan from Flow drawing)
    final stackEdge = Path()
      ..moveTo(rightPageX + w * 0.032, h * 0.24)
      ..lineTo(rightPageX + w * 0.032, h * 0.735)
      ..quadraticBezierTo(w * 0.69, h * 0.715, cx, botSpineY);
    canvas.drawPath(stackEdge, outlinePaint..strokeWidth = strokeW * 0.72);
    outlinePaint.strokeWidth = strokeW;

    // 3. Static left arched page
    final leftPage = Path()
      ..moveTo(cx, topSpineY)
      ..quadraticBezierTo(w * 0.35, h * 0.16, leftPageX, topOuterY)
      ..lineTo(leftPageX, botOuterY)
      ..quadraticBezierTo(w * 0.34, h * 0.66, cx, botSpineY);
    canvas.drawPath(leftPage, outlinePaint);

    // 4. Static right arched page + 5 crisp curved text lines (revealed underneath turning page!)
    final rightPage = buildRightPagePortalPath(size);
    if (!omitRightPageContent) {
      canvas.drawPath(rightPage, outlinePaint);
      _drawCurvedTextLines(
        canvas,
        size,
        linePaint,
        cosFactor: 1.0,
        liftY: 0.0,
      );
    } else {
      // During portal zoom, keep only the right-side outer frame while portal reveals workspace
      canvas.drawPath(rightPage, outlinePaint);
    }

    // Center spine vertical crease
    canvas.drawLine(Offset(cx, topSpineY), Offset(cx, botSpineY), outlinePaint);

    // 5. Animated 2.5D turning page (right -> left over the spine!)
    if (phase > 0.002 && phase < 0.998) {
      final eased = Curves.easeInOutSine.transform(phase);
      final angle = eased * math.pi; // 0 (right) -> pi/2 (upright) -> pi (left)
      final cosA = math.cos(angle); // +1 -> 0 -> -1
      final sinA = math.sin(angle); // 0 -> +1 -> 0 (2.5D vertical perspective arch!)

      final pageSpan = rightPageX - cx;
      final tipX = cx + pageSpan * cosA;
      final lift = h * 0.11 * sinA;
      final ctrlX = cx + pageSpan * 0.48 * cosA;

      final turningPage = Path()
        ..moveTo(cx, topSpineY)
        ..quadraticBezierTo(
          ctrlX,
          h * 0.15 - lift * 1.15,
          tipX,
          topOuterY - lift * 0.85,
        )
        ..lineTo(tipX, botOuterY - lift * 0.72)
        ..quadraticBezierTo(ctrlX, h * 0.65 - lift * 0.75, cx, botSpineY)
        ..close();

      // Opaque page fill masks the underlying page cleanly as it sweeps across the spine!
      canvas.drawPath(turningPage, pageBgPaint);
      canvas.drawPath(turningPage, outlinePaint);

      // Draw shrinking curved text lines on the front face of the turning page (`cosA > 0.15`)
      if (cosA > 0.15) {
        final fadePaint = Paint()
          ..color = accentColor.withValues(alpha: ((cosA - 0.15) / 0.85).clamp(0.0, 1.0))
          ..style = PaintingStyle.stroke
          ..strokeWidth = lineStrokeW
          ..strokeCap = StrokeCap.round
          ..isAntiAlias = true;
        _drawCurvedTextLines(
          canvas,
          size,
          fadePaint,
          cosFactor: cosA,
          liftY: lift,
        );
      }
    }

    canvas.restore();
  }

  /// Draws 5 clean curved text lines inside the right page (simplified from the 8 Flow lines
  /// so they remain super legible at 54px while faithfully echoing the Flow drawing!).
  void _drawCurvedTextLines(
    Canvas canvas,
    Size size,
    Paint paint, {
    required double cosFactor,
    required double liftY,
  }) {
    final w = size.width;
    final h = size.height;
    final cx = w * 0.5;
    final pageSpan = w * 0.34;
    const lengths = [0.68, 0.78, 0.78, 0.74, 0.54];

    for (var i = 0; i < lengths.length; i++) {
      final t = i / (lengths.length - 1);
      final baseY = lerpDouble(h * 0.34, h * 0.60, t)!;
      final startX = cx + pageSpan * 0.17 * cosFactor;
      final endX = cx + pageSpan * (0.17 + lengths[i] * 0.80) * cosFactor;
      final midX = (startX + endX) * 0.5;
      final arch = h * 0.036;
      final lineLift = liftY * (0.45 + 0.35 * (1.0 - t));

      final line = Path()
        ..moveTo(startX, baseY - lineLift * 0.35)
        ..quadraticBezierTo(
          midX,
          baseY - arch - lineLift * 0.85,
          endX,
          baseY - arch * 0.65 - lineLift * 0.85,
        );
      canvas.drawPath(line, paint);
    }
  }

  @override
  bool shouldRepaint(covariant BookPainter oldDelegate) {
    return oldDelegate.accentColor != accentColor ||
        oldDelegate.pageFillColor != pageFillColor ||
        oldDelegate.fixedScale != fixedScale ||
        oldDelegate.omitRightPageContent != omitRightPageContent;
  }
}
