import 'package:material_ui/material_ui.dart';

import 'app_theme_spec.dart';

/// Atmospheric canvas rendering the active theme's subtle background watermark
/// inside an isolated `RepaintBoundary` so foreground motion stays 60/120fps.
class WatermarkCanvas extends StatelessWidget {
  const WatermarkCanvas({
    super.key,
    required this.child,
  });

  final Widget child;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return ColoredBox(
      color: spec.backgroundColor,
      child: Stack(
        fit: StackFit.expand,
        children: [
          if (spec.watermarkAsset != null)
            Positioned.fill(
              child: IgnorePointer(
                child: RepaintBoundary(
                  child: Opacity(
                    opacity: spec.watermarkOpacity.clamp(0.0, 0.25),
                    child: ColorFiltered(
                      colorFilter: ColorFilter.mode(
                        spec.watermarkColor ?? spec.accentColor,
                        BlendMode.srcATop,
                      ),
                      child: Image.asset(
                        spec.watermarkAsset!,
                        fit: BoxFit.cover,
                        cacheWidth: 1280,
                        filterQuality: FilterQuality.low,
                        errorBuilder: (_, _, _) => const SizedBox.shrink(),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          child,
        ],
      ),
    );
  }
}
