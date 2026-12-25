import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../l10n/app_localizations.dart';

/// Metadata describing an available language pack (embedded EN backup, cached, or remote on GitHub).
class LanguagePackInfo {
  const LanguagePackInfo({
    required this.code,
    required this.shortCode,
    required this.nativeName,
    required this.englishName,
    this.rtl = false,
    this.file,
    this.keyCount,
    this.isEmbedded = false,
  });

  final String code;
  final String shortCode;
  final String nativeName;
  final String englishName;
  final bool rtl;
  final String? file;
  final int? keyCount;
  final bool isEmbedded;

  Locale get locale => Locale(code);
  String get fileName => file ?? '$code.json';

  factory LanguagePackInfo.fromJson(Map<String, dynamic> json) {
    final code = (json['code'] ?? 'en').toString().trim().toLowerCase();
    final shortCode =
        (json['short_code'] ?? code.toUpperCase()).toString().trim();
    final nativeName = (json['native_name'] ?? shortCode).toString().trim();
    final englishName = (json['english_name'] ?? nativeName).toString().trim();
    return LanguagePackInfo(
      code: code,
      shortCode: shortCode.toUpperCase(),
      nativeName: nativeName,
      englishName: englishName,
      rtl: json['rtl'] == true,
      file: json['file']?.toString(),
      keyCount: (json['key_count'] as num?)?.toInt(),
      isEmbedded: code == 'en',
    );
  }

  Map<String, dynamic> toJson() => {
        'code': code,
        'short_code': shortCode,
        'native_name': nativeName,
        'english_name': englishName,
        'rtl': rtl,
        'file': fileName,
        'key_count': ?keyCount,
      };
}

/// Manages dynamic multi-language packs (80+ languages ready):
/// - English (`en`) is the ONLY language compiled into the app (instant offline default & key fallback).
/// - All other languages live in `assets/l10n/` on GitHub, discovered & downloaded on demand,
///   then cached locally in `SharedPreferences`.
class LocaleController extends ChangeNotifier {
  LocaleController({
    http.Client? httpClient,
    this.githubRepo = defaultGithubRepo,
    this.githubBranch = defaultGithubBranch,
    this.assetsSubpath = defaultAssetsSubpath,
  }) : _http = httpClient ?? http.Client();

  static const String defaultGithubRepo = 'Ph4nt0m1882/Ratatosk';
  static const String defaultGithubBranch = 'main';
  static const String defaultAssetsSubpath = 'assets/l10n';

  static const _activeCodeKey = 'ratatosk_locale_code_v2';
  static const _catalogCacheKey = 'ratatosk_l10n_catalog_v1';
  static const _packKeyPrefix = 'ratatosk_l10n_pack_';

  static const LanguagePackInfo embeddedEnglish = LanguagePackInfo(
    code: 'en',
    shortCode: 'EN',
    nativeName: 'English',
    englishName: 'English',
    file: 'en.json',
    isEmbedded: true,
  );

  final http.Client _http;
  final String githubRepo;
  final String githubBranch;
  final String assetsSubpath;

  String _activeCode = 'en';
  int _revision = 0;
  final Map<String, LanguagePackInfo> _catalog = {'en': embeddedEnglish};
  final Map<String, Map<String, String>> _cachedPacks = {'en': const {}};

  bool _refreshingCatalog = false;
  String? _downloadingCode;
  String? _lastError;
  bool _hasSyncedCatalogOnce = false;

  String get activeCode => _activeCode;
  int get revision => _revision;
  Locale get locale => Locale(_activeCode);

  /// Safe Locale for Flutter's built-in Material/Cupertino delegates (falls back to `en`
  /// for rare community languages so Flutter never emits delegate warnings).
  Locale get materialLocale {
    final candidate = Locale(_activeCode);
    return GlobalMaterialLocalizations.delegate.isSupported(candidate)
        ? candidate
        : const Locale('en');
  }

  TextDirection get textDirection =>
      activeLanguage.rtl ? TextDirection.rtl : TextDirection.ltr;

  LanguagePackInfo get activeLanguage =>
      _catalog[_activeCode] ?? embeddedEnglish;

  Map<String, String> get activeTranslations =>
      _cachedPacks[_activeCode] ?? const {};

  List<LanguagePackInfo> get availableLanguages {
    final list = _catalog.values.toList()
      ..sort((a, b) {
        if (a.code == 'en') return -1;
        if (b.code == 'en') return 1;
        return a.nativeName.toLowerCase().compareTo(b.nativeName.toLowerCase());
      });
    return List.unmodifiable(list);
  }

  List<String> get availableCodes => [
        for (final lang in availableLanguages) lang.code,
      ];

  bool get isRefreshingCatalog => _refreshingCatalog;
  String? get downloadingCode => _downloadingCode;
  String? get lastError => _lastError;
  bool get hasSyncedCatalogOnce => _hasSyncedCatalogOnce;

  bool isPackCached(String code) =>
      code == 'en' || _cachedPacks.containsKey(code.trim().toLowerCase());

  LanguagePackInfo? findByCode(String code) =>
      _catalog[code.trim().toLowerCase()];

  Uri get _rawIndexUri => Uri.parse(
        'https://raw.githubusercontent.com/$githubRepo/$githubBranch/$assetsSubpath/index.json',
      );

  Uri get _githubContentsUri => Uri.parse(
        'https://api.github.com/repos/$githubRepo/contents/$assetsSubpath?ref=$githubBranch',
      );

  Uri _rawPackUri(String fileName) => Uri.parse(
        'https://raw.githubusercontent.com/$githubRepo/$githubBranch/$assetsSubpath/$fileName',
      );

  /// Load saved active language, cached GitHub catalog, and downloaded packs from SharedPreferences.
  Future<void> initialize() async {
    final prefs = await SharedPreferences.getInstance();

    final rawCatalog = prefs.getString(_catalogCacheKey);
    if (rawCatalog != null && rawCatalog.isNotEmpty) {
      try {
        final decoded = jsonDecode(rawCatalog);
        if (decoded is List) {
          for (final item in decoded.whereType<Map<String, dynamic>>()) {
            final info = LanguagePackInfo.fromJson(item);
            _catalog[info.code] = info;
          }
        }
      } catch (_) {
        // Ignore malformed cache cleanly.
      }
    }

    for (final key in prefs.getKeys()) {
      if (!key.startsWith(_packKeyPrefix)) continue;
      final code = key.substring(_packKeyPrefix.length).toLowerCase();
      final rawPack = prefs.getString(key);
      if (rawPack == null || rawPack.isEmpty) continue;
      final parsed = _parseTranslationJson(rawPack);
      if (parsed != null) {
        _cachedPacks[code] = parsed;
      }
    }

    final savedCode = prefs.getString(_activeCodeKey)?.trim().toLowerCase();
    if (savedCode != null && savedCode.isNotEmpty) {
      if (savedCode == 'en' || _cachedPacks.containsKey(savedCode)) {
        _activeCode = savedCode;
      }
    }

    _revision++;
    notifyListeners();
  }

  /// Fetch the live list of available languages from GitHub (`index.json` + Contents API fallback).
  Future<void> refreshAvailableLanguages() async {
    if (_refreshingCatalog) return;
    _refreshingCatalog = true;
    _lastError = null;
    notifyListeners();

    var fetchedAnyRemote = false;

    try {
      final res = await _http
          .get(_rawIndexUri, headers: const {'Accept': 'application/json'})
          .timeout(const Duration(seconds: 10));
      if (res.statusCode == 200) {
        _mergeIndexJson(res.body);
        fetchedAnyRemote = true;
      }
    } catch (_) {
      // Fall through to Contents API fallback.
    }

    try {
      final dirRes = await _http
          .get(
            _githubContentsUri,
            headers: const {'Accept': 'application/vnd.github+json'},
          )
          .timeout(const Duration(seconds: 10));
      if (dirRes.statusCode == 200) {
        final decoded = jsonDecode(dirRes.body);
        if (decoded is List) {
          for (final item in decoded.whereType<Map<String, dynamic>>()) {
            final name = (item['name'] ?? '').toString();
            if (!name.endsWith('.json') || name == 'index.json') continue;
            final code = name.substring(0, name.length - 5).toLowerCase();
            if (code.isEmpty) continue;
            _catalog.putIfAbsent(
              code,
              () => LanguagePackInfo(
                code: code,
                shortCode: code.toUpperCase(),
                nativeName: code.toUpperCase(),
                englishName: code.toUpperCase(),
                file: name,
                isEmbedded: code == 'en',
              ),
            );
          }
          fetchedAnyRemote = true;
        }
      }
    } catch (_) {
      // Ignore secondary discovery failure if offline or rate-limited.
    }

    if (!fetchedAnyRemote) {
      _lastError =
          'Unable to reach GitHub language catalog (using cached & built-in English).';
    } else {
      await _persistCatalog();
    }

    _hasSyncedCatalogOnce = true;
    _refreshingCatalog = false;
    notifyListeners();
  }

  /// Switch active language by ISO code, downloading the pack from GitHub on demand if not cached.
  Future<bool> setLocaleByCode(
    String code, {
    bool forceRedownload = false,
  }) async {
    final norm = code.trim().toLowerCase();
    if (norm.isEmpty) return false;

    if (norm == 'en') {
      _activeCode = 'en';
      _lastError = null;
      _revision++;
      notifyListeners();
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_activeCodeKey, 'en');
      return true;
    }

    if (!_catalog.containsKey(norm)) {
      await refreshAvailableLanguages();
    }

    if (!forceRedownload && _cachedPacks.containsKey(norm)) {
      _activeCode = norm;
      _lastError = null;
      _revision++;
      notifyListeners();
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_activeCodeKey, norm);
      return true;
    }

    _downloadingCode = norm;
    _lastError = null;
    notifyListeners();

    try {
      final info = _catalog[norm];
      final fileName = info?.fileName ?? '$norm.json';
      Map<String, String>? pack;

      try {
        final res = await _http
            .get(
              _rawPackUri(fileName),
              headers: const {'Accept': 'application/json'},
            )
            .timeout(const Duration(seconds: 12));
        if (res.statusCode == 200) {
          pack = _parseTranslationJson(res.body);
        }
      } catch (_) {
        pack = null;
      }

      if (pack == null) {
        _lastError = 'Language pack "$norm" could not be downloaded from GitHub.';
        return false;
      }

      _cachedPacks[norm] = pack;
      _catalog.putIfAbsent(
        norm,
        () => LanguagePackInfo(
          code: norm,
          shortCode: norm.toUpperCase(),
          nativeName: norm.toUpperCase(),
          englishName: norm.toUpperCase(),
          file: fileName,
        ),
      );
      _activeCode = norm;
      _revision++;

      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('$_packKeyPrefix$norm', jsonEncode(pack));
      await prefs.setString(_activeCodeKey, norm);
      await _persistCatalog();
      return true;
    } finally {
      _downloadingCode = null;
      notifyListeners();
    }
  }

  Future<bool> setLocale(Locale next) => setLocaleByCode(next.languageCode);

  void _mergeIndexJson(String rawBody) {
    final decoded = jsonDecode(rawBody);
    final rawList = decoded is Map<String, dynamic>
        ? decoded['languages']
        : (decoded is List ? decoded : null);
    if (rawList is! List) return;
    for (final item in rawList.whereType<Map<String, dynamic>>()) {
      final info = LanguagePackInfo.fromJson(item);
      if (info.code.isEmpty) continue;
      _catalog[info.code] = info;
    }
    _catalog['en'] = _catalog['en'] ?? embeddedEnglish;
  }

  Future<void> _persistCatalog() async {
    final prefs = await SharedPreferences.getInstance();
    final encoded = jsonEncode([
      for (final item in _catalog.values) item.toJson(),
    ]);
    await prefs.setString(_catalogCacheKey, encoded);
  }

  Map<String, String>? _parseTranslationJson(String rawBody) {
    try {
      final decoded = jsonDecode(rawBody);
      if (decoded is! Map) return null;
      final out = <String, String>{};
      for (final entry in decoded.entries) {
        final k = entry.key.toString();
        if (k.startsWith('@')) continue;
        if (entry.value is String) {
          out[k] = entry.value as String;
        }
      }
      return out;
    } catch (_) {
      return null;
    }
  }
}

extension AppL10nContextX on BuildContext {
  AppLocalizations get l10n => AppLocalizations.of(this)!;
}
