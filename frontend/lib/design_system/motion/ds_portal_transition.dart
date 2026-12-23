import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../primitives/ds_vector_anim.dart';
import 'ds_motion.dart';

/// 120 FPS Vector Cutout Portal Zoom overlay:
/// Scales a static vector mesh (`DsVectorAnimData` with genuine `evenOdd` transparent
/// cutouts such as a punched-out D-pad cross & buttons) exponentially around [holeAnchor]
/// (`1x -> ~900x`), revealing [destinationChild] directly THROUGH the vector hole
/// with infinite vector sharpness and zero inner widget relayouts!
class DsPortalZoomOverlay extends StatelessWidget {
  const DsPortalZoomOverlay({
    super.key,
    required this.progress,
    required this.originRect,
    required this.vectorData,
    required this.destinationChild,
    this.frameIndex = 0,
    this.palette,
    this.holeAnchor,
    this.holeClearFraction = 0.055,
    this.interiorMaskRect,
  });

  /// Animation progress `0.0 -> 1.0`.
  final Animation<double> progress;

  /// Screen rect of the icon inside the root `Stack`.
  final Rect originRect;

  /// Parsed vector mesh containing punched-out hole(s).
  final DsVectorAnimData vectorData;

  /// Which frame of [vectorData] to freeze and zoom (0 for idle, or last frame after dash!).
  final int frameIndex;

  /// Target workspace revealed through the expanding cutout hole.
  final Widget destinationChild;

  final DsLowPolyPalette? palette;

  /// Normalized `(0..1, 0..1)` hole center; defaults to frame's primary punched hole.
  final Offset? holeAnchor;

  /// Fraction of [originRect.width] guaranteed to be completely clear inside the hole.
  final double holeClearFraction;

  /// Normalized interior body plate of the vector icon that is 100% covered by solid
  /// foreground EXCEPT at the punched holes, masking [destinationChild] outside the icon.
  final Rect? interiorMaskRect;

  @override
  Widget build(BuildContext context) {
    final useLast = frameIndex > 0 && frameIndex >= vectorData.frames.length - 1;
    final hole = vectorData.primaryHole(useLastFrame: useLast);
    final anchor = holeAnchor ?? hole?.center ?? const Offset(0.2939, 0.4541);
    final maskRect =
        interiorMaskRect ?? vectorData.interiorMaskFor(useLastFrame: useLast);
    final clearFraction = hole != null
        ? math.max(holeClearFraction, math.min(hole.nw, hole.nh) * 0.30)
        : holeClearFraction;

    return LayoutBuilder(
      builder: (context, constraints) {
        final stage = constraints.biggest;
        final holeScreen = Offset(
          originRect.left + originRect.width * anchor.dx,
          originRect.top + originRect.height * anchor.dy,
        );
        final maxCornerDist = [
          (holeScreen - Offset.zero).distance,
          (holeScreen - Offset(stage.width, 0)).distance,
          (holeScreen - Offset(0, stage.height)).distance,
          (holeScreen - Offset(stage.width, stage.height)).distance,
        ].reduce(math.max);

        final initialClearRadius = math.max(
          1.2,
          originRect.shortestSide * clearFraction * 0.5,
        );
        // Scale needed so the inner cross intersection completely clears all 4 screen corners
        final maxScale = (maxCornerDist * 1.15) / initialClearRadius;

        final cachedDest = RepaintBoundary(child: destinationChild);

        return AnimatedBuilder(
          animation: progress,
          builder: (context, _) {
            final rawT = progress.value.clamp(0.0, 1.0);
            if (rawT <= 0.0) return const SizedBox.shrink();

            final curvedT = DsMotion.settle.transform(rawT);
            // Logarithmic/exponential optical zoom so perceptual speed stays smooth from 1x to full clear
            final scale = math.pow(maxScale, curvedT).toDouble();

            // Transform the interior mask rect around holeScreen by `scale`
            final left0 = originRect.left + originRect.width * maskRect.left;
            final top0 = originRect.top + originRect.height * maskRect.top;
            final right0 = originRect.left + originRect.width * maskRect.right;
            final bottom0 =
                originRect.top + originRect.height * maskRect.bottom;

            final clipRect = Rect.fromLTRB(
              holeScreen.dx + (left0 - holeScreen.dx) * scale,
              holeScreen.dy + (top0 - holeScreen.dy) * scale,
              holeScreen.dx + (right0 - holeScreen.dx) * scale,
              holeScreen.dy + (bottom0 - holeScreen.dy) * scale,
            );

            return Stack(
              fit: StackFit.expand,
              children: [
                // Destination workspace visible ONLY inside the zooming gamepad's holes!
                ClipRect(
                  clipper: _FixedRectClipper(clipRect),
                  child: cachedDest,
                ),
                // Infinite-resolution vector silhouette zooming straight past the camera
                IgnorePointer(
                  child: CustomPaint(
                    painter: _ZoomingVectorPainter(
                      data: vectorData,
                      frameIndex: frameIndex,
                      palette: palette,
                      originRect: originRect,
                      holeAnchor: anchor,
                      holeScreen: holeScreen,
                      scale: scale,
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

class _FixedRectClipper extends CustomClipper<Rect> {
  const _FixedRectClipper(this.rect);
  final Rect rect;

  @override
  Rect getClip(Size size) => rect;

  @override
  bool shouldReclip(covariant _FixedRectClipper oldClipper) =>
      oldClipper.rect != rect;
}

class _ZoomingVectorPainter extends CustomPainter {
  const _ZoomingVectorPainter({
    required this.data,
    required this.frameIndex,
    required this.palette,
    required this.originRect,
    required this.holeAnchor,
    required this.holeScreen,
    required this.scale,
  });

  final DsVectorAnimData data;
  final int frameIndex;
  final DsLowPolyPalette? palette;
  final Rect originRect;
  final Offset holeAnchor;
  final Offset holeScreen;
  final double scale;

  @override
  void paint(Canvas canvas, Size size) {
    final baseScale = originRect.shortestSide / data.viewBox;
    final totalScale = baseScale * scale;
    final holeSvg = Offset(
      data.viewBox * holeAnchor.dx,
      data.viewBox * holeAnchor.dy,
    );

    canvas.save();
    canvas.translate(holeScreen.dx, holeScreen.dy);
    canvas.scale(totalScale, totalScale);
    canvas.translate(-holeSvg.dx, -holeSvg.dy);
    data.paintFrame(
      canvas,
      frameIndex: frameIndex,
      palette: palette,
      strokeWidth: 0.35,
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(covariant _ZoomingVectorPainter oldDelegate) {
    return oldDelegate.scale != scale ||
        oldDelegate.frameIndex != frameIndex ||
        oldDelegate.data != data ||
        oldDelegate.palette != palette ||
        oldDelegate.originRect != originRect;
  }
}
