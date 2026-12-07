class UserSession {
  UserSession({
    required this.serverUrl,
    required this.accessToken,
    required this.userId,
    required this.username,
    required this.isAdmin,
    this.refreshToken,
  });

  final String serverUrl;
  String accessToken;
  String? refreshToken;
  final String userId;
  final String username;
  final bool isAdmin;

  bool get isOfflineDemo => accessToken == 'demo_preview_token';

  Map<String, dynamic> toJson() => {
        'server_url': serverUrl,
        'access_token': accessToken,
        'refresh_token': refreshToken,
        'user_id': userId,
        'username': username,
        'is_admin': isAdmin,
      };

  factory UserSession.fromJson(Map<String, dynamic> json) {
    return UserSession(
      serverUrl: (json['server_url'] as String?) ?? 'http://127.0.0.1:8000',
      accessToken: (json['access_token'] as String?) ?? '',
      refreshToken: json['refresh_token'] as String?,
      userId: (json['user_id'] as String?) ?? '',
      username: (json['username'] as String?) ?? '',
      isAdmin: (json['is_admin'] as bool?) ?? false,
    );
  }
}
