import 'dart:convert';

import 'package:flutter_svg/flutter_svg.dart';
import 'package:material_ui/material_ui.dart';

import '../../../core/network/ratatosk_api_client.dart';
import '../../../design_system/design_system.dart';

/// Displays an auto-updated brand SVG logo (for a provider like `google`/`openai`
/// OR a model family like `gemini`/`gemma`/`claude`) cached by the backend from
/// `@lobehub/lobe-icons` & `models.dev/logos`.
///
/// Theme-aware:
/// - Standard / Lore / Custom themes -> vibrant official brand colors (`color=true`)
/// - High-Contrast & Colorblind themes -> crisp monochrome (`color=false`, full
///   white on dark or full black on light) so accessibility contrast stays intact.
class ProviderLogoBadge extends StatefulWidget {
  const ProviderLogoBadge({
    super.key,
    required this.providerId,
    required this.apiClient,
    this.size = 18,
    this.color,
    this.monochromeTint,
  });

  /// Provider slug (`google`, `openai`, `anthropic`...) or model family (`gemini`, `gemma`...).
  final String providerId;
  final RatatoskApiClient apiClient;
  final double size;

  /// Overrides automatic theme color-vs-monochrome selection when non-null.
  final bool? color;

  /// Foreground tint applied when rendering a monochrome SVG (defaults to `spec.textColor`).
  final Color? monochromeTint;

  static void clearCache() {
    _svgCache.clear();
    _inFlight.clear();
  }

  static final Map<String, String?> _svgCache = {};
  static final Map<String, Future<String?>> _inFlight = {};

  @override
  State<ProviderLogoBadge> createState() => _ProviderLogoBadgeState();
}

class _ProviderLogoBadgeState extends State<ProviderLogoBadge> {
  String? _svg;
  bool _loaded = false;
  bool _activeUseColor = true;
  String? _loadedKey;

  bool _resolveUseColor(AppThemeSpec spec) {
    if (widget.color != null) return widget.color!;
    if (spec.highContrastBorder ||
        spec.category == ThemeCategory.accessibility) {
      return false;
    }
    return true;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncLogo();
  }

  @override
  void didUpdateWidget(covariant ProviderLogoBadge oldWidget) {
    super.didUpdateWidget(oldWidget);
    _syncLogo();
  }

  void _syncLogo() {
    final spec = context.ds;
    final useColor = _resolveUseColor(spec);
    final hasToken =
        widget.apiClient.accessToken != null &&
        widget.apiClient.accessToken!.isNotEmpty;
    final key =
        '${widget.apiClient.baseUrl}|${widget.providerId.toLowerCase()}|${useColor ? 'c' : 'm'}|${hasToken ? '1' : '0'}';
    if (_loadedKey == key) return;
    _loadedKey = key;
    _activeUseColor = useColor;

    final cacheKey =
        '${widget.apiClient.baseUrl}|${widget.providerId.toLowerCase()}|${useColor ? 'c' : 'm'}';

    if (ProviderLogoBadge._svgCache.containsKey(cacheKey)) {
      _svg = ProviderLogoBadge._svgCache[cacheKey];
      _loaded = true;
      return;
    }

    if (!hasToken) {
      _svg = null;
      _loaded = false;
      return;
    }

    final future = ProviderLogoBadge._inFlight.putIfAbsent(cacheKey, () async {
      try {
        final bytes = await widget.apiClient.getBytes(
          '/chat/providers/${Uri.encodeComponent(widget.providerId)}/logo',
          query: {'color': useColor},
          timeout: const Duration(seconds: 6),
        );
        final text = utf8.decode(bytes, allowMalformed: true).trim();
        if (text.toLowerCase().contains('<svg')) {
          final normalized = _normalizeSvgForFlutter(text);
          ProviderLogoBadge._svgCache[cacheKey] = normalized;
          return normalized;
        }
        return null;
      } catch (_) {
        // Do NOT permanently cache transient auth/network errors.
        return null;
      } finally {
        ProviderLogoBadge._inFlight.remove(cacheKey);
      }
    });

    future.then((val) {
      if (!mounted || _loadedKey != key) return;
      setState(() {
        _svg = val;
        _loaded = val != null;
      });
    });
  }

  static String _normalizeSvgForFlutter(String svg) {
    final cleaned = svg
        .replaceAll(RegExp(r'\s(?:width|height)="\d*\.?\d+em"', caseSensitive: false), '')
        .replaceAll(RegExp(r'\sstyle="[^"]*"', caseSensitive: false), '');
    final defsRe = RegExp(r'<defs\b[^>]*>.*?</defs>', caseSensitive: false, dotAll: true);
    final defs = defsRe.allMatches(cleaned).map((m) => m.group(0)!).join();
    if (defs.isEmpty) return cleaned;
    final withoutDefs = cleaned.replaceAll(defsRe, '');
    return withoutDefs.replaceFirstMapped(
      RegExp(r'<svg\b[^>]*>', caseSensitive: false),
      (m) => '${m.group(0)}$defs',
    );
  }

  static bool _isMonochromeSvg(String svg) {
    final low = svg.toLowerCase();
    if (low.contains('lineargradient') || low.contains('radialgradient')) {
      return false;
    }
    if (low.contains('currentcolor')) return true;
    final colorMatches = RegExp(
      r'(?:fill|stroke)\s*=\s*"([^"]+)"',
    ).allMatches(low);
    for (final m in colorMatches) {
      final val = (m.group(1) ?? '').trim();
      if (val.isEmpty ||
          val == 'none' ||
          val == 'currentcolor' ||
          val == 'black' ||
          val == 'white' ||
          val == '#000' ||
          val == '#000000' ||
          val == '#fff' ||
          val == '#ffffff') {
        continue;
      }
      return false;
    }
    return true;
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final tint = widget.monochromeTint ?? spec.textColor;
    if (_loaded && _svg != null && _svg!.isNotEmpty) {
      final shouldTint = !_activeUseColor || _isMonochromeSvg(_svg!);
      return SizedBox(
        width: widget.size,
        height: widget.size,
        child: SvgPicture.string(
          _svg!,
          width: widget.size,
          height: widget.size,
          fit: BoxFit.contain,
          colorFilter: shouldTint
              ? ColorFilter.mode(tint, BlendMode.srcIn)
              : null,
        ),
      );
    }
    return Icon(
      Icons.hub_outlined,
      size: widget.size,
      color: widget.monochromeTint ?? spec.accentColor,
    );
  }
}
