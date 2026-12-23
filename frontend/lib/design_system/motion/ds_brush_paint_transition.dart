import 'dart:math' as math;
import 'dart:ui' show lerpDouble;

import 'package:material_ui/material_ui.dart';

/// 120 FPS Accelerating Giant Brush Screen-Paint Reveal:
/// Launches the artist brush from [originRect], scales it up into a giant brush
/// with subtle 2.5D tilt, and sweeps 4 accelerating overlapping zig-zag strokes
/// across the entire viewport — painting [destinationChild] directly onto the screen
/// behind every stroke with zero inner widget relayouts!
class DsBrushPaintOverlay extends StatelessWidget {
  const DsBrushPaintOverlay({
    super.key,
    required this.progress,
    required this.originRect,
    required this.accentColor,
    required this.brushBuilder,
    required this.destinationChild,
  });

  /// Animation progress `0.0 -> 1.0`.
  final Animation<double> progress;

  /// Screen rect of the brush emblem inside the root `Stack`.
  final Rect originRect;

  final Color accentColor;

  /// Paints the giant brush at `(size, color, bristleBend)` cleanly without `saveLayer`.
  final void Function(Canvas canvas, Size size, Color color, double bristleBend)
      brushBuilder;

  /// Target workspace revealed behind the painted brush strokes.
  final Widget destinationChild;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final stage = constraints.biggest;
        final cachedDest = RepaintBoundary(child: destinationChild);

        // 4 overlapping zig-zag sweeps covering 100% of all 4 screen corners
        final waypoints = <Offset>[
          Offset(-stage.width * 0.14, stage.height * 0.08),
          Offset(stage.width * 1.14, stage.height * 0.22),
          Offset(-stage.width * 0.14, stage.height * 0.52),
          Offset(stage.width * 1.14, stage.height * 0.78),
          Offset(-stage.width * 0.22, stage.height * 0.96),
        ];

        // Dense polyline samples along the 4 zig-zag sweeps (~84 points total)
        final samples = _sampleZigZag(waypoints, samplesPerSegment: 20);
        final strokeRadius = math.max(stage.height * 0.29, stage.width * 0.16);

        return AnimatedBuilder(
          animation: progress,
          builder: (context, _) {
            final t = progress.value.clamp(0.0, 1.0);
            if (t <= 0.0) return const SizedBox.shrink();

            // Phase A [0.00..0.14]: brush swoops from card to top-left while swelling giant
            // Phase B [0.14..0.96]: accelerating 4-stroke zig-zag painting the entire screen!
            // Phase C [0.96..1.00]: brush exits cleanly off-screen & full window settled
            final startCenter = originRect.center;
            final giantBrushSize = math.max(220.0, stage.shortestSide * 0.42);

            Offset tipPos;
            double brushSize;
            double brushAngle;
            double bristleBend;
            double paintProgress;

            if (t < 0.14) {
              final u = Curves.easeOutCubic.transform(t / 0.14);
              tipPos = Offset.lerp(startCenter, waypoints.first, u)!;
              brushSize = lerpDouble(originRect.shortestSide * 1.24, giantBrushSize, u)!;
              brushAngle = lerpDouble(0.15, -0.22, u)!;
              bristleBend = lerpDouble(0.4, -0.5, u)!;
              paintProgress = 0.0;
            } else {
              final rawSweep = ((t - 0.14) / 0.84).clamp(0.0, 1.0);
              // Accelerating curve: starts expressive on pass 1, whips fast across passes 2-4!
              paintProgress = math.pow(rawSweep, 1.38).toDouble();
              final exactIdx = paintProgress * (samples.length - 1);
              final idx = exactIdx.floor().clamp(0, samples.length - 2);
              final frac = exactIdx - idx;
              tipPos = Offset.lerp(samples[idx], samples[idx + 1], frac)!;

              final vel = samples[idx + 1] - samples[idx];
              final goingRight = vel.dx >= 0;
              brushSize = giantBrushSize * (1.0 + 0.10 * math.sin(rawSweep * math.pi));
              brushAngle = goingRight ? -0.34 : 0.28;
              bristleBend = goingRight ? -0.82 : 0.82;
            }

            final paintClip = paintProgress > 0.0
                ? _buildPaintMaskPath(samples, paintProgress, strokeRadius)
                : Path();

            final brushOpacity = t > 0.94
                ? (1.0 - (t - 0.94) / 0.06).clamp(0.0, 1.0)
                : 1.0;

            return Stack(
              fit: StackFit.expand,
              children: [
                // 1. Target workspace painted onto the screen behind every brush stroke!
                if (paintProgress > 0.0)
                  ClipPath(
                    clipper: _PaintMaskClipper(paintClip),
                    child: cachedDest,
                  ),

                // 2. Subtle wet-paint accent gleam trailing behind the moving brush tip
                if (paintProgress > 0.0 && paintProgress < 0.995)
                  IgnorePointer(
                    child: CustomPaint(
                      painter: _WetEdgePainter(
                        samples: samples,
                        progress: paintProgress,
                        radius: strokeRadius,
                        accentColor: accentColor,
                      ),
                    ),
                  ),

                // 3. Giant 2.5D artist brush sweeping across the foreground
                if (brushOpacity > 0.01)
                  IgnorePointer(
                    child: CustomPaint(
                      painter: _GiantBrushOverlayPainter(
                        tipPosition: tipPos,
                        brushSize: brushSize,
                        angleRad: brushAngle,
                        bristleBend: bristleBend,
                        opacity: brushOpacity,
                        accentColor: accentColor,
                        brushBuilder: brushBuilder,
                      ),
                    ),
                  ),
              ],
            );
          },
        );
      },
    );
  }

  static List<Offset> _sampleZigZag(
    List<Offset> pts, {
    required int samplesPerSegment,
  }) {
    final out = <Offset>[];
    for (var i = 0; i < pts.length - 1; i++) {
      final a = pts[i];
      final b = pts[i + 1];
      // Slight organic arc bowing on each brush stroke
      final mid = Offset((a.dx + b.dx) * 0.5, (a.dy + b.dy) * 0.5);
      final ctrl = Offset(mid.dx, mid.dy + (i.isEven ? -26.0 : 26.0));
      for (var s = 0; s < samplesPerSegment; s++) {
        final t = s / samplesPerSegment;
        final inv = 1.0 - t;
        final x = inv * inv * a.dx + 2 * inv * t * ctrl.dx + t * t * b.dx;
        final y = inv * inv * a.dy + 2 * inv * t * ctrl.dy + t * t * b.dy;
        out.add(Offset(x, y));
      }
    }
    out.add(pts.last);
    return out;
  }

  /// Fast non-zero union of rounded capsules covering the painted path up to [progress].
  static Path _buildPaintMaskPath(
    List<Offset> samples,
    double progress,
    double radius,
  ) {
    final path = Path()..fillType = PathFillType.nonZero;
    final exactIdx = progress * (samples.length - 1);
    final lastIdx = exactIdx.floor().clamp(0, samples.length - 2);
    final frac = exactIdx - lastIdx;
    final tip = Offset.lerp(samples[lastIdx], samples[lastIdx + 1], frac)!;

    for (var i = 0; i <= lastIdx; i++) {
      final a = samples[i];
      final b = (i == lastIdx) ? tip : samples[i + 1];
      _addCapsule(path, a, b, radius);
    }
    return path;
  }

  static void _addCapsule(Path path, Offset a, Offset b, double r) {
    final dx = b.dx - a.dx;
    final dy = b.dy - a.dy;
    final len = math.sqrt(dx * dx + dy * dy);
    path.addOval(Rect.fromCircle(center: b, radius: r));
    if (len < 0.5) {
      path.addOval(Rect.fromCircle(center: a, radius: r));
      return;
    }
    final nx = -dy / len * r;
    final ny = dx / len * r;
    path
      ..moveTo(a.dx + nx, a.dy + ny)
      ..lineTo(b.dx + nx, b.dy + ny)
      ..lineTo(b.dx - nx, b.dy - ny)
      ..lineTo(a.dx - nx, a.dy - ny)
      ..close();
  }
}

class _PaintMaskClipper extends CustomClipper<Path> {
  const _PaintMaskClipper(this.path);
  final Path path;

  @override
  Path getClip(Size size) => path;

  @override
  bool shouldReclip(covariant _PaintMaskClipper oldClipper) => true;
}

class _WetEdgePainter extends CustomPainter {
  const _WetEdgePainter({
    required this.samples,
    required this.progress,
    required this.radius,
    required this.accentColor,
  });

  final List<Offset> samples;
  final double progress;
  final double radius;
  final Color accentColor;

  @override
  void paint(Canvas canvas, Size size) {
    final exactIdx = progress * (samples.length - 1);
    final endIdx = exactIdx.floor().clamp(1, samples.length - 1);
    final startIdx = math.max(0, endIdx - 10);

    for (var i = startIdx + 1; i <= endIdx; i++) {
      final frac = (i - startIdx) / math.max(1, endIdx - startIdx);
      final alpha = (0.34 * frac * frac).clamp(0.0, 0.34);
      canvas.drawLine(
        samples[i - 1],
        samples[i],
        Paint()
          ..color = accentColor.withValues(alpha: alpha)
          ..strokeWidth = radius * (1.2 + 0.5 * frac)
          ..strokeCap = StrokeCap.round,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _WetEdgePainter oldDelegate) =>
      oldDelegate.progress != progress;
}

class _GiantBrushOverlayPainter extends CustomPainter {
  const _GiantBrushOverlayPainter({
    required this.tipPosition,
    required this.brushSize,
    required this.angleRad,
    required this.bristleBend,
    required this.opacity,
    required this.accentColor,
    required this.brushBuilder,
  });

  final Offset tipPosition;
  final double brushSize;
  final double angleRad;
  final double bristleBend;
  final double opacity;
  final Color accentColor;
  final void Function(Canvas canvas, Size size, Color color, double bristleBend)
      brushBuilder;

  @override
  void paint(Canvas canvas, Size size) {
    // Position the brush so its bristle tip (bottom-left of brush box) sits right on `tipPosition`
    final tipLocal = Offset(brushSize * 0.32, brushSize * 0.85);

    canvas.save();
    canvas.translate(tipPosition.dx, tipPosition.dy);
    // Subtle 2.5D perspective skew + dynamic wrist angle for depth as it sweeps across the glass
    final mat = Matrix4.identity()
      ..setEntry(3, 2, 0.0012)
      ..rotateY(bristleBend * 0.22)
      ..rotateZ(angleRad);
    canvas.transform(mat.storage);
    canvas.translate(-tipLocal.dx, -tipLocal.dy);

    final sz = Size(brushSize, brushSize);
    // Soft direct shadow (zero saveLayer allocation -> locked 120 FPS)
    canvas.save();
    canvas.translate(8, 12);
    brushBuilder(
      canvas,
      sz,
      Colors.black.withValues(alpha: 0.32 * opacity),
      bristleBend,
    );
    canvas.restore();

    brushBuilder(
      canvas,
      sz,
      accentColor.withValues(alpha: opacity),
      bristleBend,
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _GiantBrushOverlayPainter oldDelegate) =>
      oldDelegate.tipPosition != tipPosition ||
      oldDelegate.brushSize != brushSize ||
      oldDelegate.angleRad != angleRad ||
      oldDelegate.bristleBend != bristleBend ||
      oldDelegate.opacity != opacity;
}
