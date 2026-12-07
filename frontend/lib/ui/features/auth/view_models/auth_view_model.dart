import 'dart:async';

import 'package:flutter/foundation.dart';

import '../../../../data/repositories/auth_repository.dart';
import '../../../../data/services/ratatosk_api_client.dart';
import '../../../../domain/models/user_session.dart';

class AuthViewModel extends ChangeNotifier {
  AuthViewModel({required this._authRepository}) {
    RatatoskApiClient.onSessionInvalidated = _handleRemoteSessionInvalidated;
  }

  final AuthRepository _authRepository;
  final RatatoskApiClient _keepAliveClient = RatatoskApiClient();
  Timer? _slidingRenewTimer;

  UserSession? _session;
  UserSession? get session => _session;

  bool _isLoading = false;
  bool get isLoading => _isLoading;

  String? _errorMessage;
  String? get errorMessage => _errorMessage;

  String _initialServerUrl = 'http://127.0.0.1:8000';
  String get initialServerUrl => _initialServerUrl;

  String _initialUsername = 'ratatosk';
  String get initialUsername => _initialUsername;

  void _startSlidingRenewTimer() {
    _slidingRenewTimer?.cancel();
    final active = _session;
    if (active == null || active.isOfflineDemo) return;
    // Proactively renew every 8 minutes so the 15-min access token stays continuously valid
    _slidingRenewTimer = Timer.periodic(const Duration(minutes: 8), (_) async {
      final current = _session;
      if (current == null || current.isOfflineDemo) return;
      await _keepAliveClient.renewOrRefreshSession(current);
    });
  }

  void _handleRemoteSessionInvalidated() {
    _slidingRenewTimer?.cancel();
    if (_session != null) {
      _session = null;
      unawaited(_authRepository.signOut());
      notifyListeners();
    }
  }

  Future<void> restoreSession() async {
    final restored = await _authRepository.restoreSavedSession();
    if (restored != null) {
      _session = restored;
      _startSlidingRenewTimer();
      notifyListeners();
    }
  }

  Future<void> loadHints() async {
    final (url, username) = await _authRepository.loadSavedLoginHints();
    _initialServerUrl = url;
    _initialUsername = username;
    notifyListeners();
  }

  Future<bool> login({
    required String serverUrl,
    required String username,
    required String password,
  }) async {
    _isLoading = true;
    _errorMessage = null;
    notifyListeners();

    try {
      _session = await _authRepository.signIn(
        serverUrl: serverUrl,
        username: username,
        password: password,
      );
      _startSlidingRenewTimer();
      return true;
    } catch (e) {
      _errorMessage = e.toString().replaceFirst('Exception: ', '');
      return false;
    } finally {
      _isLoading = false;
      notifyListeners();
    }
  }

  void enterOfflinePreview({String serverUrl = 'http://127.0.0.1:8000'}) {
    _slidingRenewTimer?.cancel();
    _errorMessage = null;
    _session = UserSession(
      serverUrl: serverUrl,
      accessToken: 'demo_preview_token',
      userId: 'demo_user',
      username: 'Explorateur',
      isAdmin: true,
    );
    notifyListeners();
  }

  void logout() {
    _slidingRenewTimer?.cancel();
    unawaited(_authRepository.signOut());
    _session = null;
    notifyListeners();
  }

  @override
  void dispose() {
    _slidingRenewTimer?.cancel();
    if (RatatoskApiClient.onSessionInvalidated ==
        _handleRemoteSessionInvalidated) {
      RatatoskApiClient.onSessionInvalidated = null;
    }
    super.dispose();
  }
}
