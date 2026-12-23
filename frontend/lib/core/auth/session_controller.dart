import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../network/ratatosk_api_client.dart';

class UserProfile {
  const UserProfile({
    required this.id,
    required this.username,
    required this.isAdmin,
    this.isActive = true,
  });

  final String id;
  final String username;
  final bool isAdmin;
  final bool isActive;

  String get initial =>
      username.trim().isEmpty ? 'R' : username.trim()[0].toUpperCase();

  factory UserProfile.fromJson(Map<String, dynamic> json) {
    return UserProfile(
      id: (json['id'] ?? '').toString(),
      username: (json['username'] ?? 'User').toString(),
      isAdmin: (json['is_admin'] as bool?) ?? false,
      isActive: (json['is_active'] as bool?) ?? true,
    );
  }
}

enum ServerConnectionState { unknown, checking, online, unreachable }

/// Persists server URL + JWT tokens, handles `/auth/login`, `/auth/refresh`,
/// `/auth/logout`, `/health/ready`, and `/db/users/me`.
class SessionController extends ChangeNotifier {
  SessionController({RatatoskApiClient? apiClient})
      : api = apiClient ?? RatatoskApiClient() {
    api.onTokenExpired = _refreshAccessToken;
  }

  static const _kServerUrl = 'ratatosk_server_url_v1';
  static const _kAccessToken = 'ratatosk_access_token_v1';
  static const _kRefreshToken = 'ratatosk_refresh_token_v1';

  final RatatoskApiClient api;

  ServerConnectionState _connectionState = ServerConnectionState.unknown;
  UserProfile? _user;
  String? _refreshToken;
  bool _busy = false;
  String? _errorMessage;

  ServerConnectionState get connectionState => _connectionState;
  UserProfile? get user => _user;
  bool get isAuthenticated =>
      api.accessToken != null && api.accessToken!.isNotEmpty && _user != null;
  bool get isBusy => _busy;
  String? get errorMessage => _errorMessage;
  String get serverUrl => api.baseUrl;

  Future<void> restore() async {
    final prefs = await SharedPreferences.getInstance();
    final savedUrl = prefs.getString(_kServerUrl);
    final savedAccess = prefs.getString(_kAccessToken);
    _refreshToken = prefs.getString(_kRefreshToken);
    if (savedUrl != null && savedUrl.isNotEmpty) {
      api.configure(baseUrl: savedUrl);
    }
    if (savedAccess != null && savedAccess.isNotEmpty) {
      api.configure(accessToken: savedAccess);
    }
    notifyListeners();

    final reachable = await checkServerHealth();
    if (!reachable) return;

    if (api.accessToken != null && api.accessToken!.isNotEmpty) {
      await _loadProfileSilently();
    } else if (_refreshToken != null && _refreshToken!.isNotEmpty) {
      final renewed = await _refreshAccessToken();
      if (renewed != null) {
        await _loadProfileSilently();
      }
    }
  }

  Future<bool> checkServerHealth([String? overrideUrl]) async {
    if (overrideUrl != null && overrideUrl.trim().isNotEmpty) {
      api.configure(baseUrl: overrideUrl);
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_kServerUrl, api.baseUrl);
    }
    _connectionState = ServerConnectionState.checking;
    notifyListeners();

    try {
      await api.getJson(
        '/health/ready',
        timeout: const Duration(seconds: 4),
      );
      _connectionState = ServerConnectionState.online;
      _errorMessage = null;
      notifyListeners();
      return true;
    } catch (_) {
      _connectionState = ServerConnectionState.unreachable;
      notifyListeners();
      return false;
    }
  }

  Future<bool> login({
    required String serverUrl,
    required String username,
    required String password,
    bool rememberMe = true,
  }) async {
    _busy = true;
    _errorMessage = null;
    api.configure(baseUrl: serverUrl);
    notifyListeners();

    try {
      final data = await api.postForm(
        '/auth/login',
        fields: {
          'username': username.trim(),
          'password': password,
        },
        query: {
          'remember_me': rememberMe,
          'device_name': 'Ratatosk Desktop',
        },
      ) as Map<String, dynamic>;

      final access = (data['access_token'] ?? '').toString();
      final refresh = data['refresh_token']?.toString();
      if (access.isEmpty) {
        throw const RatatoskApiException(
          statusCode: 500,
          message: 'Empty access token received.',
        );
      }

      api.configure(accessToken: access);
      _refreshToken = refresh;
      _connectionState = ServerConnectionState.online;

      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_kServerUrl, api.baseUrl);
      await prefs.setString(_kAccessToken, access);
      if (refresh != null && refresh.isNotEmpty) {
        await prefs.setString(_kRefreshToken, refresh);
      } else {
        await prefs.remove(_kRefreshToken);
      }

      final me = await api.getJson('/db/users/me') as Map<String, dynamic>;
      _user = UserProfile.fromJson(me);
      _busy = false;
      notifyListeners();
      return true;
    } catch (e) {
      _errorMessage = e is RatatoskApiException ? e.message : e.toString();
      _busy = false;
      notifyListeners();
      return false;
    }
  }

  Future<void> logout() async {
    final token = _refreshToken;
    if (token != null && token.isNotEmpty) {
      try {
        await api.postJson('/auth/logout', body: {'refresh_token': token});
      } catch (_) {
        // Best effort remote session revoke.
      }
    }
    api.clearToken();
    _refreshToken = null;
    _user = null;
    _errorMessage = null;
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_kAccessToken);
    await prefs.remove(_kRefreshToken);
    notifyListeners();
  }

  Future<void> _loadProfileSilently() async {
    try {
      final me = await api.getJson('/db/users/me') as Map<String, dynamic>;
      _user = UserProfile.fromJson(me);
      notifyListeners();
    } catch (_) {
      api.clearToken();
      _user = null;
      notifyListeners();
    }
  }

  Future<String?> _refreshAccessToken() async {
    final refresh = _refreshToken;
    if (refresh == null || refresh.isEmpty) return null;
    try {
      final data = await api.postJson(
        '/auth/refresh',
        body: {'refresh_token': refresh},
      ) as Map<String, dynamic>;
      final nextAccess = (data['access_token'] ?? '').toString();
      final nextRefresh = data['refresh_token']?.toString();
      if (nextAccess.isEmpty) return null;

      api.configure(accessToken: nextAccess);
      if (nextRefresh != null && nextRefresh.isNotEmpty) {
        _refreshToken = nextRefresh;
      }
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_kAccessToken, nextAccess);
      if (_refreshToken != null) {
        await prefs.setString(_kRefreshToken, _refreshToken!);
      }
      return nextAccess;
    } catch (_) {
      _refreshToken = null;
      api.clearToken();
      _user = null;
      notifyListeners();
      return null;
    }
  }
}
