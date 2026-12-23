import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app_theme_spec.dart';

/// Persists active theme selection and user-created custom themes locally.
class ThemeController extends ChangeNotifier {
  ThemeController({
    List<AppThemeSpec>? systemThemes,
    List<AppThemeSpec>? accessibilityThemes,
    String defaultThemeId = 'nidhogg',
  })  : systemThemes = systemThemes ?? AppThemeSpec.builtInSystemThemes,
        accessibilityThemes =
            accessibilityThemes ?? AppThemeSpec.builtInAccessibilityThemes,
        _activeThemeId = defaultThemeId;

  static const _activeKey = 'ds_active_theme_id';
  static const _customsKey = 'ds_custom_themes_v1';

  final List<AppThemeSpec> systemThemes;
  final List<AppThemeSpec> accessibilityThemes;

  String _activeThemeId;
  final List<AppThemeSpec> _customThemes = [];

  List<AppThemeSpec> get customThemes => List.unmodifiable(_customThemes);

  List<AppThemeSpec> get allThemes => [
        ...systemThemes,
        ...accessibilityThemes,
        ..._customThemes,
      ];

  String get activeThemeId => _activeThemeId;

  AppThemeSpec get activeTheme => allThemes.firstWhere(
        (t) => t.id == _activeThemeId,
        orElse: () => systemThemes.last,
      );

  Future<void> initialize() async {
    final prefs = await SharedPreferences.getInstance();
    final rawCustoms = prefs.getString(_customsKey);
    if (rawCustoms != null && rawCustoms.isNotEmpty) {
      try {
        final decoded = jsonDecode(rawCustoms);
        if (decoded is List) {
          _customThemes
            ..clear()
            ..addAll(
              decoded
                  .whereType<Map<String, dynamic>>()
                  .map(AppThemeSpec.fromJson),
            );
        }
      } catch (_) {
        // Ignore malformed custom theme JSON cleanly.
      }
    }
    final savedId = prefs.getString(_activeKey);
    if (savedId != null && allThemes.any((t) => t.id == savedId)) {
      _activeThemeId = savedId;
    }
    notifyListeners();
  }

  Future<void> selectTheme(String themeId) async {
    if (!allThemes.any((t) => t.id == themeId)) return;
    if (_activeThemeId == themeId) return;
    _activeThemeId = themeId;
    notifyListeners();
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_activeKey, themeId);
  }

  Future<void> upsertCustomTheme(AppThemeSpec spec, {bool activate = true}) async {
    final normalized = spec.copyWith(category: ThemeCategory.custom);
    final idx = _customThemes.indexWhere((t) => t.id == normalized.id);
    if (idx >= 0) {
      _customThemes[idx] = normalized;
    } else {
      _customThemes.add(normalized);
    }
    if (activate) {
      _activeThemeId = normalized.id;
    }
    notifyListeners();
    await _persist();
  }

  Future<void> deleteCustomTheme(String themeId) async {
    _customThemes.removeWhere((t) => t.id == themeId);
    if (_activeThemeId == themeId) {
      _activeThemeId = systemThemes.last.id;
    }
    notifyListeners();
    await _persist();
  }

  String exportCustomThemesJson() =>
      const JsonEncoder.withIndent('  ').convert(
        _customThemes.map((t) => t.toJson()).toList(),
      );

  Future<void> _persist() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_activeKey, _activeThemeId);
    await prefs.setString(
      _customsKey,
      jsonEncode(_customThemes.map((t) => t.toJson()).toList()),
    );
  }
}
