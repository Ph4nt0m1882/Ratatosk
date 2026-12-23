import 'package:flutter/gestures.dart';
import 'package:material_ui/material_ui.dart';

/// Category inside the signature 6 + 4 + Custom theme matrix.
enum ThemeCategory { system, accessibility, custom }

/// Custom scroll behavior removing default Android/Material overscroll glow.
class DsScrollBehavior extends MaterialScrollBehavior {
  const DsScrollBehavior();

  @override
  Set<PointerDeviceKind> get dragDevices => const {
        PointerDeviceKind.touch,
        PointerDeviceKind.mouse,
        PointerDeviceKind.trackpad,
        PointerDeviceKind.stylus,
      };

  @override
  Widget buildOverscrollIndicator(
    BuildContext context,
    Widget child,
    ScrollableDetails details,
  ) {
    return child;
  }
}

/// Autonomous theme specification carrying the developer's visual DNA:
/// 6 built-in themes (Light, Light HC, Lore Light, Dark, Dark HC, Lore Dark),
/// 4 colorblind accessibility palettes, and unlimited custom user themes.
class AppThemeSpec extends ThemeExtension<AppThemeSpec> {
  const AppThemeSpec({
    required this.id,
    required this.name,
    required this.category,
    required this.brightness,
    required this.backgroundColor,
    required this.surfaceColor,
    required this.headerColor,
    required this.textColor,
    required this.subtextColor,
    required this.accentColor,
    required this.borderColor,
    this.dangerColor = const Color(0xFFDC2626),
    this.successColor = const Color(0xFF16A34A),
    this.warningColor = const Color(0xFFD97706),
    this.highContrastBorder = false,
    this.watermarkAsset,
    this.watermarkColor,
    this.watermarkOpacity = 0.07,
    this.subtitle,
  });

  final String id;
  final String name;
  final ThemeCategory category;
  final Brightness brightness;
  final Color backgroundColor;
  final Color surfaceColor;
  final Color headerColor;
  final Color textColor;
  final Color subtextColor;
  final Color accentColor;
  final Color borderColor;
  final Color dangerColor;
  final Color successColor;
  final Color warningColor;
  final bool highContrastBorder;
  final String? watermarkAsset;
  final Color? watermarkColor;
  final double watermarkOpacity;
  final String? subtitle;

  bool get isDark => brightness == Brightness.dark;
  double get borderWidth => highContrastBorder ? 2.0 : 1.0;

  Color get onAccent =>
      accentColor.computeLuminance() > 0.5 ? Colors.black : Colors.white;

  /// Tabular numeric text style so live counters/costs never jitter.
  TextStyle tabular(TextStyle base) => base.copyWith(
        fontFeatures: const [FontFeature.tabularFigures()],
      );

  /// De-Materialized ThemeData: strips default M3 splash/ripple/highlight chrome.
  ThemeData toThemeData() {
    final scheme = ColorScheme(
      brightness: brightness,
      primary: accentColor,
      onPrimary: onAccent,
      secondary: accentColor,
      onSecondary: onAccent,
      error: dangerColor,
      onError: Colors.white,
      surface: surfaceColor,
      onSurface: textColor,
    );

    return ThemeData(
      useMaterial3: true,
      brightness: brightness,
      scaffoldBackgroundColor: backgroundColor,
      colorScheme: scheme,
      dividerColor: borderColor,
      splashFactory: NoSplash.splashFactory,
      splashColor: Colors.transparent,
      highlightColor: Colors.transparent,
      hoverColor: accentColor.withValues(alpha: 0.06),
      focusColor: accentColor.withValues(alpha: 0.14),
      textSelectionTheme: TextSelectionThemeData(
        cursorColor: accentColor,
        selectionColor: accentColor.withValues(alpha: 0.24),
        selectionHandleColor: accentColor,
      ),
      tooltipTheme: TooltipThemeData(
        waitDuration: const Duration(milliseconds: 450),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        decoration: BoxDecoration(
          color: headerColor,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: borderColor, width: borderWidth),
        ),
        textStyle: TextStyle(color: textColor, fontSize: 12),
      ),
      extensions: <ThemeExtension<dynamic>>[this],
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'name': name,
        'category': category.name,
        'brightness': brightness.name,
        'backgroundColor': backgroundColor.toARGB32(),
        'surfaceColor': surfaceColor.toARGB32(),
        'headerColor': headerColor.toARGB32(),
        'textColor': textColor.toARGB32(),
        'subtextColor': subtextColor.toARGB32(),
        'accentColor': accentColor.toARGB32(),
        'borderColor': borderColor.toARGB32(),
        'dangerColor': dangerColor.toARGB32(),
        'successColor': successColor.toARGB32(),
        'warningColor': warningColor.toARGB32(),
        'highContrastBorder': highContrastBorder,
        'watermarkAsset': watermarkAsset,
        'watermarkColor': watermarkColor?.toARGB32(),
        'watermarkOpacity': watermarkOpacity,
        'subtitle': subtitle,
      };

  factory AppThemeSpec.fromJson(Map<String, dynamic> json) {
    return AppThemeSpec(
      id: (json['id'] as String?) ?? 'custom_${DateTime.now().millisecondsSinceEpoch}',
      name: (json['name'] as String?) ?? 'Custom',
      category: ThemeCategory.values.firstWhere(
        (c) => c.name == json['category'],
        orElse: () => ThemeCategory.custom,
      ),
      brightness: json['brightness'] == Brightness.light.name
          ? Brightness.light
          : Brightness.dark,
      backgroundColor: Color((json['backgroundColor'] as num).toInt()),
      surfaceColor: Color((json['surfaceColor'] as num).toInt()),
      headerColor: Color((json['headerColor'] as num).toInt()),
      textColor: Color((json['textColor'] as num).toInt()),
      subtextColor: Color((json['subtextColor'] as num).toInt()),
      accentColor: Color((json['accentColor'] as num).toInt()),
      borderColor: Color((json['borderColor'] as num).toInt()),
      dangerColor: json['dangerColor'] != null
          ? Color((json['dangerColor'] as num).toInt())
          : const Color(0xFFDC2626),
      successColor: json['successColor'] != null
          ? Color((json['successColor'] as num).toInt())
          : const Color(0xFF16A34A),
      warningColor: json['warningColor'] != null
          ? Color((json['warningColor'] as num).toInt())
          : const Color(0xFFD97706),
      highContrastBorder: (json['highContrastBorder'] as bool?) ?? false,
      watermarkAsset: json['watermarkAsset'] as String?,
      watermarkColor: json['watermarkColor'] != null
          ? Color((json['watermarkColor'] as num).toInt())
          : null,
      watermarkOpacity: (json['watermarkOpacity'] as num?)?.toDouble() ?? 0.07,
      subtitle: json['subtitle'] as String?,
    );
  }

  @override
  AppThemeSpec copyWith({
    String? id,
    String? name,
    ThemeCategory? category,
    Brightness? brightness,
    Color? backgroundColor,
    Color? surfaceColor,
    Color? headerColor,
    Color? textColor,
    Color? subtextColor,
    Color? accentColor,
    Color? borderColor,
    Color? dangerColor,
    Color? successColor,
    Color? warningColor,
    bool? highContrastBorder,
    String? watermarkAsset,
    Color? watermarkColor,
    double? watermarkOpacity,
    String? subtitle,
  }) {
    return AppThemeSpec(
      id: id ?? this.id,
      name: name ?? this.name,
      category: category ?? this.category,
      brightness: brightness ?? this.brightness,
      backgroundColor: backgroundColor ?? this.backgroundColor,
      surfaceColor: surfaceColor ?? this.surfaceColor,
      headerColor: headerColor ?? this.headerColor,
      textColor: textColor ?? this.textColor,
      subtextColor: subtextColor ?? this.subtextColor,
      accentColor: accentColor ?? this.accentColor,
      borderColor: borderColor ?? this.borderColor,
      dangerColor: dangerColor ?? this.dangerColor,
      successColor: successColor ?? this.successColor,
      warningColor: warningColor ?? this.warningColor,
      highContrastBorder: highContrastBorder ?? this.highContrastBorder,
      watermarkAsset: watermarkAsset ?? this.watermarkAsset,
      watermarkColor: watermarkColor ?? this.watermarkColor,
      watermarkOpacity: watermarkOpacity ?? this.watermarkOpacity,
      subtitle: subtitle ?? this.subtitle,
    );
  }

  @override
  AppThemeSpec lerp(ThemeExtension<AppThemeSpec>? other, double t) {
    if (other is! AppThemeSpec) return this;
    return AppThemeSpec(
      id: t < 0.5 ? id : other.id,
      name: t < 0.5 ? name : other.name,
      category: t < 0.5 ? category : other.category,
      brightness: t < 0.5 ? brightness : other.brightness,
      backgroundColor: Color.lerp(backgroundColor, other.backgroundColor, t)!,
      surfaceColor: Color.lerp(surfaceColor, other.surfaceColor, t)!,
      headerColor: Color.lerp(headerColor, other.headerColor, t)!,
      textColor: Color.lerp(textColor, other.textColor, t)!,
      subtextColor: Color.lerp(subtextColor, other.subtextColor, t)!,
      accentColor: Color.lerp(accentColor, other.accentColor, t)!,
      borderColor: Color.lerp(borderColor, other.borderColor, t)!,
      dangerColor: Color.lerp(dangerColor, other.dangerColor, t)!,
      successColor: Color.lerp(successColor, other.successColor, t)!,
      warningColor: Color.lerp(warningColor, other.warningColor, t)!,
      highContrastBorder: t < 0.5 ? highContrastBorder : other.highContrastBorder,
      watermarkAsset: t < 0.5 ? watermarkAsset : other.watermarkAsset,
      watermarkColor: Color.lerp(watermarkColor, other.watermarkColor, t),
      watermarkOpacity:
          watermarkOpacity + (other.watermarkOpacity - watermarkOpacity) * t,
      subtitle: t < 0.5 ? subtitle : other.subtitle,
    );
  }

  /// 6 core themes: 2 standard + 2 High Contrast + 2 project lore watermarks.
  static const List<AppThemeSpec> builtInSystemThemes = [
    AppThemeSpec(
      id: 'light',
      name: 'Light',
      subtitle: 'Clair neutre',
      category: ThemeCategory.system,
      brightness: Brightness.light,
      backgroundColor: Color(0xFFF6F8FB),
      surfaceColor: Color(0xFFFFFFFF),
      headerColor: Color(0xFFEEF2F6),
      textColor: Color(0xFF0F172A),
      subtextColor: Color(0xFF64748B),
      accentColor: Color(0xFF0284C7),
      borderColor: Color(0xFFE2E8F0),
    ),
    AppThemeSpec(
      id: 'light_hc',
      name: 'Light High Contrast',
      subtitle: 'Lisibilité maximale',
      category: ThemeCategory.system,
      brightness: Brightness.light,
      backgroundColor: Color(0xFFFFFFFF),
      surfaceColor: Color(0xFFFFFFFF),
      headerColor: Color(0xFFF1F5F9),
      textColor: Color(0xFF000000),
      subtextColor: Color(0xFF1E293B),
      accentColor: Color(0xFF0000EE),
      borderColor: Color(0xFF0000EE),
      highContrastBorder: true,
    ),
    AppThemeSpec(
      id: 'yggdrasil',
      name: 'Yggdrasil',
      subtitle: 'Arbre-Monde — Sauge clair',
      category: ThemeCategory.system,
      brightness: Brightness.light,
      backgroundColor: Color(0xFFF2F7F1),
      surfaceColor: Color(0xFFF9FCF8),
      headerColor: Color(0xFFE4EFE2),
      textColor: Color(0xFF16291A),
      subtextColor: Color(0xFF4F6B54),
      accentColor: Color(0xFF2E7D32),
      borderColor: Color(0xFFD3E4D0),
      watermarkAsset: 'assets/images/yggdrasil.webp',
      watermarkColor: Color(0xFF2E5A35),
      watermarkOpacity: 0.085,
    ),
    AppThemeSpec(
      id: 'dark',
      name: 'Dark',
      subtitle: 'Sombre ardoise',
      category: ThemeCategory.system,
      brightness: Brightness.dark,
      backgroundColor: Color(0xFF0B1322),
      surfaceColor: Color(0xFF121E32),
      headerColor: Color(0xFF1B2B45),
      textColor: Color(0xFFF1F5F9),
      subtextColor: Color(0xFF94A3B8),
      accentColor: Color(0xFF38BDF8),
      borderColor: Color(0xFF243855),
    ),
    AppThemeSpec(
      id: 'dark_hc',
      name: 'Dark High Contrast',
      subtitle: 'Contraste maximal sombre',
      category: ThemeCategory.system,
      brightness: Brightness.dark,
      backgroundColor: Color(0xFF000000),
      surfaceColor: Color(0xFF050505),
      headerColor: Color(0xFF121212),
      textColor: Color(0xFFFFFFFF),
      subtextColor: Color(0xFFD4D4D8),
      accentColor: Color(0xFF00FF66),
      borderColor: Color(0xFF00FF66),
      highContrastBorder: true,
    ),
    AppThemeSpec(
      id: 'nidhogg',
      name: 'Nidhogg',
      subtitle: 'Racines d\'Obsidienne — Pourpre sombre',
      category: ThemeCategory.system,
      brightness: Brightness.dark,
      backgroundColor: Color(0xFF0B080C),
      surfaceColor: Color(0xFF150E16),
      headerColor: Color(0xFF211521),
      textColor: Color(0xFFF5EEF2),
      subtextColor: Color(0xFF9E8A95),
      accentColor: Color(0xFFB91C1C),
      borderColor: Color(0xFF2F1B26),
      watermarkAsset: 'assets/images/nidhoggr.webp',
      watermarkColor: Color(0xFF7F1D1D),
      watermarkOpacity: 0.11,
    ),
  ];

  /// 4 dedicated color-vision accessibility themes.
  static const List<AppThemeSpec> builtInAccessibilityThemes = [
    AppThemeSpec(
      id: 'a11y_protanopia',
      name: 'Protanopie',
      subtitle: 'Daltonisme rouge — Bleu & Or',
      category: ThemeCategory.accessibility,
      brightness: Brightness.dark,
      backgroundColor: Color(0xFF0D1322),
      surfaceColor: Color(0xFF172036),
      headerColor: Color(0xFF212D4A),
      textColor: Color(0xFFF8FAFC),
      subtextColor: Color(0xFFA5B4FC),
      accentColor: Color(0xFFEAB308),
      borderColor: Color(0xFF3B82F6),
    ),
    AppThemeSpec(
      id: 'a11y_deuteranopia',
      name: 'Deutéranopie',
      subtitle: 'Daltonisme vert — Indigo & Ambre',
      category: ThemeCategory.accessibility,
      brightness: Brightness.dark,
      backgroundColor: Color(0xFF101223),
      surfaceColor: Color(0xFF1A1D36),
      headerColor: Color(0xFF262A4D),
      textColor: Color(0xFFF8FAFC),
      subtextColor: Color(0xFFC7D2FE),
      accentColor: Color(0xFFF59E0B),
      borderColor: Color(0xFF6366F1),
    ),
    AppThemeSpec(
      id: 'a11y_tritanopia',
      name: 'Tritanopie',
      subtitle: 'Daltonisme bleu-jaune — Sarcelle & Corail',
      category: ThemeCategory.accessibility,
      brightness: Brightness.dark,
      backgroundColor: Color(0xFF0B171A),
      surfaceColor: Color(0xFF13262B),
      headerColor: Color(0xFF1C363D),
      textColor: Color(0xFFF0FDFA),
      subtextColor: Color(0xFF99F6E4),
      accentColor: Color(0xFFF43F5E),
      borderColor: Color(0xFF14B8A6),
    ),
    AppThemeSpec(
      id: 'a11y_monochrome',
      name: 'Achromatopsie',
      subtitle: 'Monochrome — Nuances de gris haute lisibilité',
      category: ThemeCategory.accessibility,
      brightness: Brightness.dark,
      backgroundColor: Color(0xFF09090B),
      surfaceColor: Color(0xFF18181B),
      headerColor: Color(0xFF27272A),
      textColor: Color(0xFFFAFAFA),
      subtextColor: Color(0xFFA1A1AA),
      accentColor: Color(0xFFE4E4E7),
      borderColor: Color(0xFF52525B),
    ),
  ];

  static List<AppThemeSpec> get allBuiltIns => [
        ...builtInSystemThemes,
        ...builtInAccessibilityThemes,
      ];
}

extension AppThemeContextX on BuildContext {
  AppThemeSpec get ds =>
      Theme.of(this).extension<AppThemeSpec>() ??
      AppThemeSpec.builtInSystemThemes.last;
}
