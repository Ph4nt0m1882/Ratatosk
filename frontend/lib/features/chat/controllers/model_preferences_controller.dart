import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../../core/auth/session_controller.dart';
import '../../../core/network/ratatosk_api_client.dart';
import '../models/model_preferences.dart';

/// Manages the local `model.yaml` preference file + opt-in multi-device DB sync
/// via `GET/PUT/DELETE /db/preferences/model.yaml`.
class ModelPreferencesController extends ChangeNotifier {
  ModelPreferencesController({
    required this.session,
    this.persistToDisk = false,
  }) {
    session.addListener(_onSessionChanged);
  }

  static const preferenceKey = 'model.yaml';
  static const _kPrefsYamlKey = 'ratatosk_model_yaml_v1';
  static const _kSyncEnabledKey = 'ratatosk_model_yaml_sync_v1';

  final SessionController session;

  /// When true (production desktop/mobile builds), mirrors directly to the real
  /// `model.yaml` file on disk inside the user's OS config directory.
  final bool persistToDisk;

  ModelPreferencesData _data = const ModelPreferencesData();
  bool _syncToDb = false;
  bool _loaded = false;
  bool _syncing = false;
  String? _syncError;
  String? _localFilePath;

  ModelPreferencesData get data => _data;
  bool get syncToDb => _syncToDb;
  bool get isLoaded => _loaded;
  bool get isSyncing => _syncing;
  String? get syncError => _syncError;
  String? get localFilePath => _localFilePath;

  String get rawYaml => serializeModelPreferencesYaml(_data);

  List<String> modelsForTask(String task) => _data.modelsForTask(task);
  bool isFavorite(String task, String modelId) =>
      _data.containsModel(task, modelId);

  Future<void> load() async {
    final prefs = await SharedPreferences.getInstance();
    _syncToDb = prefs.getBool(_kSyncEnabledKey) ?? false;

    String? loadedRaw;
    if (persistToDisk && !kIsWeb) {
      final path = _resolveLocalYamlPath();
      _localFilePath = path;
      if (path != null) {
        try {
          final f = File(path);
          if (await f.exists()) {
            loadedRaw = await f.readAsString();
          }
        } catch (_) {
          // Fall back to SharedPreferences calmly.
        }
      }
    }

    loadedRaw ??= prefs.getString(_kPrefsYamlKey);
    if (loadedRaw != null && loadedRaw.trim().isNotEmpty) {
      _data = parseModelPreferencesYaml(loadedRaw);
    }

    _loaded = true;
    notifyListeners();

    if (_syncToDb && session.isAuthenticated) {
      await pullFromDb();
    }
  }

  void _onSessionChanged() {
    if (session.isAuthenticated && _syncToDb) {
      pullFromDb();
    }
  }

  Future<void> setSyncToDb(bool enabled) async {
    if (_syncToDb == enabled) return;
    _syncToDb = enabled;
    _syncError = null;
    notifyListeners();

    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(_kSyncEnabledKey, enabled);

    if (enabled && session.isAuthenticated) {
      // Pull remote if it exists; otherwise push our current local model.yaml up!
      final pulled = await pullFromDb();
      if (!pulled && !_data.isEmpty) {
        await pushToDb();
      }
    }
  }

  Future<bool> pullFromDb() async {
    if (!session.isAuthenticated) return false;
    _syncing = true;
    _syncError = null;
    notifyListeners();
    try {
      final raw = await session.api.getJson('/db/preferences/$preferenceKey');
      if (raw is Map<String, dynamic> && raw['content'] is String) {
        final content = raw['content'] as String;
        _data = parseModelPreferencesYaml(content);
        await _persistLocal(content);
        notifyListeners();
        return true;
      }
      return false;
    } on RatatoskApiException catch (e) {
      if (e.statusCode != 404) {
        _syncError = e.message;
      }
      return false;
    } catch (e) {
      _syncError = e.toString();
      return false;
    } finally {
      _syncing = false;
      notifyListeners();
    }
  }

  Future<void> pushToDb() async {
    if (!_syncToDb || !session.isAuthenticated) return;
    _syncing = true;
    _syncError = null;
    notifyListeners();
    try {
      await session.api.putJson(
        '/db/preferences/$preferenceKey',
        body: {'content': rawYaml, 'format': 'yaml'},
      );
    } on RatatoskApiException catch (e) {
      _syncError = e.message;
    } catch (e) {
      _syncError = e.toString();
    } finally {
      _syncing = false;
      notifyListeners();
    }
  }

  Future<void> addModel(String task, String modelId) async {
    final clean = modelId.trim();
    if (clean.isEmpty) return;
    final current = List<String>.from(_data.modelsForTask(task));
    if (current.contains(clean)) return;
    current.add(clean);
    await _commit(_data.copyWithTaskList(task, current));
  }

  Future<void> removeModel(String task, String modelId) async {
    final current = List<String>.from(_data.modelsForTask(task))
      ..remove(modelId);
    await _commit(_data.copyWithTaskList(task, current));
  }

  Future<void> toggleModel(String task, String modelId) async {
    if (isFavorite(task, modelId)) {
      await removeModel(task, modelId);
    } else {
      await addModel(task, modelId);
    }
  }

  Future<void> moveModel(String task, int oldIndex, int newIndex) async {
    final current = List<String>.from(_data.modelsForTask(task));
    if (oldIndex < 0 ||
        oldIndex >= current.length ||
        newIndex < 0 ||
        newIndex >= current.length ||
        oldIndex == newIndex) {
      return;
    }
    final item = current.removeAt(oldIndex);
    current.insert(newIndex, item);
    await _commit(_data.copyWithTaskList(task, current));
  }

  Future<void> saveRawYaml(String yamlText) async {
    final parsed = parseModelPreferencesYaml(yamlText);
    await _commit(parsed);
  }

  Future<void> _commit(ModelPreferencesData next) async {
    _data = next;
    _syncError = null;
    notifyListeners();
    await _persistLocal(rawYaml);
    if (_syncToDb && session.isAuthenticated) {
      await pushToDb();
    }
  }

  Future<void> _persistLocal(String yamlContent) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_kPrefsYamlKey, yamlContent);

    if (persistToDisk && !kIsWeb) {
      final path = _localFilePath ?? _resolveLocalYamlPath();
      _localFilePath = path;
      if (path != null) {
        try {
          final f = File(path);
          await f.parent.create(recursive: true);
          await f.writeAsString(yamlContent);
        } catch (_) {
          // SharedPreferences fallback remains valid.
        }
      }
    }
  }

  static String? _resolveLocalYamlPath() {
    if (kIsWeb) return null;
    final env = Platform.environment;
    if (Platform.isWindows) {
      final appData = env['APPDATA'];
      if (appData != null && appData.isNotEmpty) {
        return '$appData\\Ratatosk\\$preferenceKey';
      }
    } else if (Platform.isMacOS) {
      final home = env['HOME'];
      if (home != null && home.isNotEmpty) {
        return '$home/Library/Application Support/Ratatosk/$preferenceKey';
      }
    } else {
      final xdg = env['XDG_CONFIG_HOME'];
      final home = env['HOME'];
      final base = (xdg != null && xdg.isNotEmpty)
          ? xdg
          : (home != null && home.isNotEmpty ? '$home/.config' : null);
      if (base != null) {
        return '$base/ratatosk/$preferenceKey';
      }
    }
    return null;
  }

  @override
  void dispose() {
    session.removeListener(_onSessionChanged);
    super.dispose();
  }
}
