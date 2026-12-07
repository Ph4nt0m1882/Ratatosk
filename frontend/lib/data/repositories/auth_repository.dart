import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import '../../domain/models/user_session.dart';
import '../services/ratatosk_api_client.dart';

class AuthRepository {
  AuthRepository({required this._apiClient}) {
    RatatoskApiClient.onTokensRotated = saveSession;
  }

  final RatatoskApiClient _apiClient;

  static const String _serverUrlKey = 'ratatosk_server_url';
  static const String _usernameKey = 'ratatosk_last_username';
  static const String _savedSessionKey = 'ratatosk_saved_session_v1';

  UserSession? _currentSession;
  UserSession? get currentSession => _currentSession;

  Future<(String, String)> loadSavedLoginHints() async {
    final prefs = await SharedPreferences.getInstance();
    final url = prefs.getString(_serverUrlKey) ?? 'http://127.0.0.1:8000';
    final username = prefs.getString(_usernameKey) ?? 'ratatosk';
    return (url, username);
  }

  Future<void> saveSession(UserSession session) async {
    if (session.isOfflineDemo) return;
    _currentSession = session;
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_serverUrlKey, session.serverUrl);
    await prefs.setString(_usernameKey, session.username);
    await prefs.setString(_savedSessionKey, jsonEncode(session.toJson()));
  }

  Future<UserSession?> restoreSavedSession() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_savedSessionKey);
    if (raw == null || raw.isEmpty) return null;

    try {
      final decoded = jsonDecode(raw) as Map<String, dynamic>;
      final session = UserSession.fromJson(decoded);
      if (session.accessToken.isEmpty || session.userId.isEmpty) {
        await prefs.remove(_savedSessionKey);
        return null;
      }

      // Ensure the access token is fresh right on startup (via renew or refresh token)
      final renewed = await _apiClient.renewOrRefreshSession(session);
      if (!renewed) {
        await prefs.remove(_savedSessionKey);
        return null;
      }

      _currentSession = session;
      await saveSession(session);
      return session;
    } catch (_) {
      return null;
    }
  }

  Future<UserSession> signIn({
    required String serverUrl,
    required String username,
    required String password,
  }) async {
    final session = await _apiClient.login(
      serverUrl: serverUrl,
      username: username,
      password: password,
      rememberMe: true,
    );
    await saveSession(session);
    return session;
  }

  Future<void> signOut() async {
    final prev = _currentSession;
    _currentSession = null;
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_savedSessionKey);
    if (prev != null && !prev.isOfflineDemo) {
      await _apiClient.logoutSession(prev);
    }
  }
}
