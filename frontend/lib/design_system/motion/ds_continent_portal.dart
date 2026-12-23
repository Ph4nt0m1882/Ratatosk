import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import 'ds_motion.dart';

/// 120 FPS Continent / Silhouette Portal Zoom overlay:
/// Expands a custom vector silhouette [portalPath] exponentially (`1x -> full screen`)
/// from [originRect] around [zoomAnchor], revealing [destinationChild] directly THROUGH
/// the shape (with a crisp glowing coastline rim) while [surroundingPainter] zooms
/// outward past the edges of the viewport with zero inner widget relayouts!
class DsSilhouettePortalOverlay extends StatelessWidget {
  const DsSilhouettePortalOverlay({
    super.key,
    required this.progress,
    required this.originRect,
    required this.portalPathBuilder,
    required this.accentColor,
    required this.destinationChild,
    this.surroundingPainter,
    this.initialScale = 1.0,
    this.initialClearRadiusFactor = 0.14,
  });

  /// Animation progress `0.0 -> 1.0`.
  final Animation<double> progress;

  /// Screen rect of the emblem inside the root `Stack`.
  final Rect originRect;

  /// Builds the silhouette `Path` in local coordinates (`0..originRect.size`) at scale 1.0.
  final Path Function(Size emblemSize) portalPathBuilder;

  final Color accentColor;

  /// Target workspace revealed through the expanding silhouette.
  final Widget destinationChild;

  /// Optional painter for the outer emblem frame (e.g. planet ring + other continents)
  /// that zooms outward alongside the expanding silhouette.
  final CustomPainter? surroundingPainter;

  /// Starting scale of the emblem at `t = 0.0` (e.g. `1.12` after anticipation swell).
  final double initialScale;

  /// Approximate inscribed radius ratio of the silhouette inside [originRect].
  final double initialClearRadiusFactor;

  @override
  Widget build(BuildContext context) {
    final basePath = portalPathBuilder(originRect.size);
    final pathBounds = basePath.getBounds();
    final localAnchor = pathBounds.isEmpty
        ? Offset(originRect.width * 0.5, originRect.height * 0.5)
        : pathBounds.center;

    return LayoutBuilder(
      builder: (context, constraints) {
        final stage = constraints.biggest;
        final screenAnchor = originRect.topLeft + localAnchor;
        final maxCornerDist = [
          (screenAnchor - Offset.zero).distance,
          (screenAnchor - Offset(stage.width, 0)).distance,
          (screenAnchor - Offset(0, stage.height)).distance,
          (screenAnchor - Offset(stage.width, stage.height)).distance,
        ].reduce(math.max);

        final clearRadius = math.max(
          3.0,
          originRect.shortestSide * initialClearRadiusFactor * initialScale,
        );
        final maxScale = (maxCornerDist * 1.25) / clearRadius;
        final cachedDest = RepaintBoundary(child: destinationChild);

        return AnimatedBuilder(
          animation: progress,
          builder: (context, _) {
            final rawT = progress.value.clamp(0.0, 1.0);
            if (rawT <= 0.0) return const SizedBox.shrink();

            final curvedT = DsMotion.settle.transform(rawT);
            final scale =
                initialScale * math.pow(maxScale / initialScale, curvedT).toDouble();

            final matrix = Matrix4.identity()
              ..translateByDouble(screenAnchor.dx, screenAnchor.dy, 0.0, 1.0)
              ..scaleByDouble(scale, scale, 1.0, 1.0)
              ..translateByDouble(-localAnchor.dx, -localAnchor.dy, 0.0, 1.0);
            final transformedPortal = basePath.transform(matrix.storage);

            // Fade solid continent fill quickly into transparent portal window (`0.0 -> 0.18`)
            final solidFillFade = (1.0 - rawT / 0.22).clamp(0.0, 1.0);
            final rimOpacity = (1.0 - ((rawT - 0.55) / 0.45).clamp(0.0, 1.0));

            return Stack(
              fit: StackFit.expand,
              children: [
                // 1. Expanding outer globe frame rushing past the camera
                if (surroundingPainter != null)
                  IgnorePointer(
                    child: CustomPaint(
                      painter: _ScaledSurroundingPainter(
                        inner: surroundingPainter!,
                        emblemSize: originRect.size,
                        localAnchor: localAnchor,
                        screenAnchor: screenAnchor,
                        scale: scale,
                      ),
                    ),
                  ),

                // 2. Destination workspace revealed cleanly inside the continent silhouette!
                ClipPath(
                  clipper: _DirectPathClipper(transformedPortal),
                  child: cachedDest,
                ),

                // 3. Smooth morph from solid accent continent -> glowing open portal rim
                IgnorePointer(
                  child: CustomPaint(
                    painter: _PortalRimPainter(
                      path: transformedPortal,
                      accentColor: accentColor,
                      solidFillAlpha: solidFillFade,
                      rimAlpha: rimOpacity,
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
}

class _DirectPathClipper extends CustomClipper<Path> {
  const _DirectPathClipper(this.path);
  final Path path;

  @override
  Path getClip(Size size) => path;

  @override
  bool shouldReclip(covariant _DirectPathClipper oldClipper) =>
      oldClipper.path != path;
}

class _ScaledSurroundingPainter extends CustomPainter {
  const _ScaledSurroundingPainter({
    required this.inner,
    required this.emblemSize,
    required this.localAnchor,
    required this.screenAnchor,
    required this.scale,
  });

  final CustomPainter inner;
  final Size emblemSize;
  final Offset localAnchor;
  final Offset screenAnchor;
  final double scale;

  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.translate(screenAnchor.dx, screenAnchor.dy);
    canvas.scale(scale, scale);
    canvas.translate(-localAnchor.dx, -localAnchor.dy);
    inner.paint(canvas, emblemSize);
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _ScaledSurroundingPainter oldDelegate) =>
      oldDelegate.scale != scale || oldDelegate.inner != inner;
}

class _PortalRimPainter extends CustomPainter {
  const _PortalRimPainter({
    required this.path,
    required this.accentColor,
    required this.solidFillAlpha,
    required this.rimAlpha,
  });

  final Path path;
  final Color accentColor;
  final double solidFillAlpha;
  final double rimAlpha;

  @override
  void paint(Canvas canvas, Size size) {
    if (solidFillAlpha > 0.01) {
      canvas.drawPath(
        path,
        Paint()
          ..color = accentColor.withValues(alpha: solidFillAlpha)
          ..style = PaintingStyle.fill,
      );
    }
    if (rimAlpha > 0.01) {
      canvas.drawPath(
        path,
        Paint()
          ..color = accentColor.withValues(alpha: 0.9 * rimAlpha)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 2.6
          ..strokeJoin = StrokeJoin.round,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _PortalRimPainter oldDelegate) =>
      oldDelegate.path != path ||
      oldDelegate.solidFillAlpha != solidFillAlpha ||
      oldDelegate.rimAlpha != rimAlpha;
}
