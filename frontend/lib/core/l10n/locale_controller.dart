import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../l10n/app_localizations.dart';

/// Manages FR/EN application locale persisted across sessions.
class LocaleController extends ChangeNotifier {
  static const _storageKey = 'ratatosk_locale_code';

  static const List<Locale> supportedLocales = [
    Locale('fr'),
    Locale('en'),
  ];

  Locale _locale = const Locale('fr');
  Locale get locale => _locale;

  Future<void> initialize() async {
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getString(_storageKey);
    if (saved != null &&
        supportedLocales.any((l) => l.languageCode == saved)) {
      _locale = Locale(saved);
      notifyListeners();
    }
  }

  Future<void> setLocale(Locale next) async {
    if (_locale.languageCode == next.languageCode) return;
    _locale = next;
    notifyListeners();
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_storageKey, next.languageCode);
  }

  Future<void> toggleLocale() => setLocale(
        _locale.languageCode == 'fr' ? const Locale('en') : const Locale('fr'),
      );
}

extension AppL10nContextX on BuildContext {
  AppLocalizations get l10n => AppLocalizations.of(this)!;
}
