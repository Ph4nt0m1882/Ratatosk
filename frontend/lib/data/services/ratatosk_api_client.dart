import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../../domain/models/chat_models.dart';
import '../../domain/models/customization_models.dart';
import '../../domain/models/user_session.dart';

class SseFrame {
  const SseFrame({required this.event, required this.data});
  final String event;
  final Map<String, dynamic> data;
}

class RatatoskApiClient {
  RatatoskApiClient({http.Client? httpClient})
      : _client = httpClient ?? http.Client();

  final http.Client _client;

  /// Persists rotated tokens whenever any `RatatoskApiClient` instance refreshes a session.
  static Future<void> Function(UserSession session)? onTokensRotated;

  /// Invoked when both `accessToken` and `refreshToken` are rejected by the server.
  static void Function()? onSessionInvalidated;

  /// Single-flight lock preventing concurrent 401 responses from racing on single-use refresh tokens.
  static Future<bool>? _refreshInFlight;

  String _cleanUrl(String baseUrl) =>
      baseUrl.trim().replaceAll(RegExp(r'/+$'), '');

  Map<String, String> _authHeaders(String token, {bool jsonBody = false}) => {
        'Authorization': 'Bearer $token',
        if (jsonBody) 'Content-Type': 'application/json',
      };

  Future<UserSession> login({
    required String serverUrl,
    required String username,
    required String password,
    bool rememberMe = true,
  }) async {
    final cleanBase = _cleanUrl(serverUrl);
    final loginUri = Uri.parse(
      '$cleanBase/auth/login?remember_me=$rememberMe&device_name=FlutterApp',
    );

    final loginResp = await _client.post(
      loginUri,
      headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: {'username': username, 'password': password},
    );

    if (loginResp.statusCode != 200) {
      String detail = 'Identifiants invalides (${loginResp.statusCode})';
      try {
        final decoded = jsonDecode(loginResp.body) as Map<String, dynamic>;
        if (decoded['detail'] != null) detail = decoded['detail'].toString();
      } catch (_) {}
      throw Exception(detail);
    }

    final tokenData = jsonDecode(loginResp.body) as Map<String, dynamic>;
    final accessToken = tokenData['access_token'] as String;
    final refreshToken = tokenData['refresh_token'] as String?;

    final meUri = Uri.parse('$cleanBase/db/users/me');
    final meResp = await _client.get(
      meUri,
      headers: _authHeaders(accessToken),
    );
    if (meResp.statusCode != 200) {
      throw Exception('Impossible de récupérer le profil utilisateur.');
    }

    final meData = jsonDecode(meResp.body) as Map<String, dynamic>;
    return UserSession(
      serverUrl: cleanBase,
      accessToken: accessToken,
      refreshToken: refreshToken,
      userId: meData['id'] as String,
      username: meData['username'] as String,
      isAdmin: (meData['is_admin'] as bool?) ?? false,
    );
  }

  /// Sliding renewal while `accessToken` is still valid; falls back to `refreshSession` if expired.
  Future<bool> renewOrRefreshSession(UserSession session) async {
    if (session.isOfflineDemo) return true;
    try {
      final renewUri = Uri.parse('${session.serverUrl}/auth/renew');
      final resp = await _client.post(
        renewUri,
        headers: _authHeaders(session.accessToken),
      );
      if (resp.statusCode == 200) {
        final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
        final freshAccess = decoded['access_token'] as String?;
        if (freshAccess != null && freshAccess.isNotEmpty) {
          session.accessToken = freshAccess;
          await onTokensRotated?.call(session);
          return true;
        }
      }
    } catch (_) {
      // Network hiccup: don't destroy local session, try refresh if 401
    }
    return refreshSession(session, notifyInvalidOnFailure: false);
  }

  /// Exchanges the 15-day device `refreshToken` for a new `accessToken` + rotated `refreshToken`.
  Future<bool> refreshSession(
    UserSession session, {
    bool notifyInvalidOnFailure = true,
  }) async {
    if (session.isOfflineDemo) return true;
    if (_refreshInFlight != null) {
      return _refreshInFlight!;
    }

    final completer = Completer<bool>();
    _refreshInFlight = completer.future;

    try {
      final rt = session.refreshToken;
      if (rt == null || rt.isEmpty) {
        if (notifyInvalidOnFailure) onSessionInvalidated?.call();
        completer.complete(false);
        return false;
      }

      final uri = Uri.parse('${session.serverUrl}/auth/refresh');
      final resp = await _client.post(
        uri,
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'refresh_token': rt}),
      );

      if (resp.statusCode == 200) {
        final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
        final newAccess = decoded['access_token'] as String?;
        final newRefresh = decoded['refresh_token'] as String?;
        if (newAccess != null && newAccess.isNotEmpty) {
          session.accessToken = newAccess;
          if (newRefresh != null && newRefresh.isNotEmpty) {
            session.refreshToken = newRefresh;
          }
          await onTokensRotated?.call(session);
          completer.complete(true);
          return true;
        }
      }

      if (resp.statusCode == 401 && notifyInvalidOnFailure) {
        onSessionInvalidated?.call();
      }
      completer.complete(false);
      return false;
    } catch (_) {
      completer.complete(false);
      return false;
    } finally {
      _refreshInFlight = null;
    }
  }

  Future<void> logoutSession(UserSession session) async {
    final rt = session.refreshToken;
    if (rt == null || rt.isEmpty || session.isOfflineDemo) return;
    try {
      final uri = Uri.parse('${session.serverUrl}/auth/logout');
      await _client.post(
        uri,
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'refresh_token': rt}),
      );
    } catch (_) {}
  }

  Future<http.Response> _withAutoRefresh(
    UserSession session,
    Future<http.Response> Function() sendFn,
  ) async {
    var resp = await sendFn();
    if (resp.statusCode == 401 && !session.isOfflineDemo) {
      final ok = await refreshSession(session);
      if (ok) {
        resp = await sendFn();
      }
    }
    return resp;
  }

  Future<http.Response> _authGet(UserSession session, Uri uri) =>
      _withAutoRefresh(
        session,
        () => _client.get(uri, headers: _authHeaders(session.accessToken)),
      );

  Future<http.Response> _authPost(
    UserSession session,
    Uri uri, {
    Object? jsonPayload,
  }) =>
      _withAutoRefresh(
        session,
        () => _client.post(
          uri,
          headers: _authHeaders(
            session.accessToken,
            jsonBody: jsonPayload != null,
          ),
          body: jsonPayload != null ? jsonEncode(jsonPayload) : null,
        ),
      );

  Future<http.Response> _authPatch(
    UserSession session,
    Uri uri,
    Object jsonPayload,
  ) =>
      _withAutoRefresh(
        session,
        () => _client.patch(
          uri,
          headers: _authHeaders(session.accessToken, jsonBody: true),
          body: jsonEncode(jsonPayload),
        ),
      );

  Future<http.Response> _authDelete(UserSession session, Uri uri) =>
      _withAutoRefresh(
        session,
        () => _client.delete(uri, headers: _authHeaders(session.accessToken)),
      );

  Future<List<ModelInfoModel>> fetchModels(
    UserSession session, {
    bool refresh = false,
  }) async {
    final uri = Uri.parse(
      '${session.serverUrl}/chat/models${refresh ? '?refresh=true' : ''}',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur lors du chargement des modèles (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(ModelInfoModel.fromJson)
        .toList();
  }

  Future<List<ConversationSummary>> fetchConversations(
    UserSession session, {
    bool onlyNotArchived = true,
  }) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/conversations/list?only_not_archived=$onlyNotArchived',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) return const [];
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(ConversationSummary.fromJson)
        .toList();
  }

  Future<List<ChatMessageItem>> fetchMessages(
    UserSession session,
    String conversationId,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/conversations/messages'
      '?conversation_id=$conversationId&direction=before&limit=100',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) return const [];
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(ChatMessageItem.fromBackendJson)
        .toList();
  }

  Future<void> deleteConversation(
    UserSession session,
    String conversationId,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/conversations?conversation_id=$conversationId',
    );
    await _authDelete(session, uri);
  }

  Future<AttachmentRef> uploadAttachment({
    required UserSession session,
    required String filename,
    required Uint8List bytes,
  }) async {
    final uri = Uri.parse('${session.serverUrl}/db/attachments/upload');

    Future<http.StreamedResponse> sendMultipart() {
      final request = http.MultipartRequest('POST', uri)
        ..headers.addAll(_authHeaders(session.accessToken))
        ..files.add(
          http.MultipartFile.fromBytes(
            'file',
            bytes,
            filename: filename,
          ),
        );
      return _client.send(request);
    }

    var streamed = await sendMultipart();
    if (streamed.statusCode == 401 && !session.isOfflineDemo) {
      await streamed.stream.drain<void>();
      if (await refreshSession(session)) {
        streamed = await sendMultipart();
      }
    }

    final body = await streamed.stream.bytesToString();
    if (streamed.statusCode != 200) {
      throw Exception('Échec de l\'envoi de la pièce jointe (${streamed.statusCode})');
    }
    final decoded = jsonDecode(body) as Map<String, dynamic>;
    return AttachmentRef(
      id: decoded['id'] as String,
      filename: filename,
      mimeType: (decoded['mime_type'] ?? 'application/octet-stream') as String,
      isGenerated: (decoded['is_generated'] as bool?) ?? false,
    );
  }

  String buildAttachmentUrl(
    UserSession session,
    String attachmentId, {
    bool preview = false,
  }) {
    final endpoint = preview ? 'preview' : 'full';
    return '${session.serverUrl}/db/attachments/$endpoint?attachment_id=$attachmentId';
  }

  Future<Uint8List> downloadAttachmentBytes(
    UserSession session,
    String attachmentId,
  ) async {
    final uri = Uri.parse(buildAttachmentUrl(session, attachmentId));
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception(
        'Échec du téléchargement de la pièce jointe (${resp.statusCode})',
      );
    }
    return resp.bodyBytes;
  }

  Stream<SseFrame> streamChat({
    required UserSession session,
    required String model,
    required List<Map<String, dynamic>> messages,
    String? conversationId,
    String historyMode = 'eco',
    String searchMode = 'search',
    double temperature = 0.7,
    bool enableBuiltinTools = true,
    List<String> unlockedTools = const [],
    Map<String, dynamic>? instantContext,
  }) async* {
    final uri = Uri.parse('${session.serverUrl}/chat/stream');
    final encodedBody = jsonEncode({
      'model': model,
      'messages': messages,
      'conversation_id': conversationId,
      'history_mode': historyMode,
      'search_mode': searchMode,
      'temperature': temperature,
      'enable_builtin_tools': enableBuiltinTools,
      'unlocked_tools': unlockedTools,
      'instant_context': ?instantContext,
    });

    Future<http.StreamedResponse> openSse() {
      final request = http.Request('POST', uri)
        ..headers.addAll(_authHeaders(session.accessToken, jsonBody: true))
        ..body = encodedBody;
      return _client.send(request);
    }

    var response = await openSse();
    if (response.statusCode == 401 && !session.isOfflineDemo) {
      await response.stream.drain<void>();
      if (await refreshSession(session)) {
        response = await openSse();
      }
    }

    if (response.statusCode != 200) {
      final errBody = await response.stream.bytesToString();
      throw Exception('Erreur stream (${response.statusCode}): $errBody');
    }

    String currentEvent = 'message';
    final lines = response.stream
        .transform(utf8.decoder)
        .transform(const LineSplitter());

    await for (final rawLine in lines) {
      final line = rawLine.trimRight();
      if (line.isEmpty) continue;
      if (line.startsWith('event:')) {
        currentEvent = line.substring(6).trim();
      } else if (line.startsWith('data:')) {
        final dataStr = line.substring(5).trim();
        if (dataStr.isEmpty) continue;
        try {
          final parsed = jsonDecode(dataStr) as Map<String, dynamic>;
          final resolvedEvent = (parsed['type'] as String?) ?? currentEvent;
          yield SseFrame(event: resolvedEvent, data: parsed);
        } catch (_) {
          // Ignore non-JSON keepalive lines
        }
      }
    }
  }

  // ==================== USERS & PROFILE ====================

  Future<Map<String, dynamic>> fetchMyProfile(UserSession session) async {
    final uri = Uri.parse('${session.serverUrl}/db/users/me');
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur lecture profil (${resp.statusCode})');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateMyProfile(
    UserSession session,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/users/me');
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur mise à jour profil (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listUsers(UserSession session) async {
    final uri = Uri.parse('${session.serverUrl}/db/users/list');
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur chargement utilisateurs (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded.whereType<Map<String, dynamic>>().toList();
  }

  Future<Map<String, dynamic>> createUser(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/users');
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur création utilisateur (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateUser(
    UserSession session,
    String userId,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/users?id=${Uri.encodeQueryComponent(userId)}',
    );
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur modification utilisateur (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deleteUser(UserSession session, String userId) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/users?id=${Uri.encodeQueryComponent(userId)}',
    );
    final resp = await _authDelete(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur suppression utilisateur (${resp.statusCode}): ${resp.body}');
    }
  }

  // ==================== MCP SERVERS ====================

  Future<List<Map<String, dynamic>>> listMcpServers(
    UserSession session, {
    bool allUsers = false,
  }) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/mcp/list?all_users=$allUsers',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur chargement serveurs MCP (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded.whereType<Map<String, dynamic>>().toList();
  }

  Future<Map<String, dynamic>> createMcpServer(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/mcp');
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur ajout serveur MCP (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> importMcpServers(
    UserSession session,
    Map<String, dynamic> config, {
    bool isGlobal = false,
  }) async {
    final uri = Uri.parse('${session.serverUrl}/db/mcp/import');
    final resp = await _authPost(
      session,
      uri,
      jsonPayload: {
        'config': config,
        'is_global': isGlobal,
        'overwrite_existing': true,
      },
    );
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur import JSON MCP (${resp.statusCode}): ${resp.body}');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded.whereType<Map<String, dynamic>>().toList();
  }

  Future<Map<String, dynamic>> updateMcpServer(
    UserSession session,
    String serverId,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/mcp?server_id=${Uri.encodeQueryComponent(serverId)}',
    );
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur modification serveur MCP (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deleteMcpServer(UserSession session, String serverId) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/mcp?server_id=${Uri.encodeQueryComponent(serverId)}',
    );
    final resp = await _authDelete(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur suppression serveur MCP (${resp.statusCode}): ${resp.body}');
    }
  }

  // ==================== SYSTEM PROMPTS (ADMIN) ====================

  Future<List<Map<String, dynamic>>> listSystemPrompts(
    UserSession session,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/system_prompts/list');
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur chargement System Prompts (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded.whereType<Map<String, dynamic>>().toList();
  }

  Future<Map<String, dynamic>> getSystemPrompt(
    UserSession session,
    String id,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/system_prompts?id=${Uri.encodeQueryComponent(id)}',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur chargement du prompt (${resp.statusCode})');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> createSystemPrompt(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/system_prompts');
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur création System Prompt (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateSystemPrompt(
    UserSession session,
    String id,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/system_prompts?id=${Uri.encodeQueryComponent(id)}',
    );
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur modification System Prompt (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deleteSystemPrompt(UserSession session, String id) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/system_prompts?id=${Uri.encodeQueryComponent(id)}',
    );
    final resp = await _authDelete(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur suppression System Prompt (${resp.statusCode}): ${resp.body}');
    }
  }

  Future<Map<String, dynamic>> resetSystemPrompt(
    UserSession session,
    String id,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/system_prompts/reset?id=${Uri.encodeQueryComponent(id)}',
    );
    final resp = await _authPost(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur réinitialisation System Prompt (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> resetAllSystemPrompts(
    UserSession session,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/system_prompts/reset/all');
    final resp = await _authPost(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur réinitialisation globale (${resp.statusCode}): ${resp.body}');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded.whereType<Map<String, dynamic>>().toList();
  }

  // ==================== DYNAMIC SERVER SETTINGS (ADMIN) ====================

  Future<Map<String, dynamic>> getServerSettings(UserSession session) async {
    final uri = Uri.parse('${session.serverUrl}/settings');
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur lecture paramètres serveur (${resp.statusCode})');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<String>> getSupportedCurrencies(UserSession session) async {
    final uri = Uri.parse('${session.serverUrl}/settings/currencies');
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) return const ['USD', 'EUR', 'GBP'];
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded.map((e) => e.toString()).toList();
  }

  Future<Map<String, dynamic>> getInspectorModelOptions(
    UserSession session,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/settings/inspector-options');
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      return const {
        'configured_models': <String>[],
        'default_models': <String>[],
        'effective_models': <String>[],
        'available_models': <Map<String, dynamic>>[],
      };
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateServerSettings(
    UserSession session,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/settings');
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur sauvegarde paramètres (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> resetServerSettings(UserSession session) async {
    final uri = Uri.parse('${session.serverUrl}/settings/reset');
    final resp = await _authPost(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur réinitialisation paramètres (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  // ==================== OPENAI-COMPATIBLE PROVIDERS (ADMIN) ====================

  Future<List<Map<String, dynamic>>> listOpenAiCompatibleProviders(
    UserSession session,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/openai-compatible',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur chargement serveurs IA (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded.whereType<Map<String, dynamic>>().toList();
  }

  Future<Map<String, dynamic>> createOpenAiCompatibleProvider(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/openai-compatible',
    );
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur ajout serveur IA (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateOpenAiCompatibleProvider(
    UserSession session,
    String providerId,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/openai-compatible/${Uri.encodeComponent(providerId)}',
    );
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur modification serveur IA (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deleteOpenAiCompatibleProvider(
    UserSession session,
    String providerId,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/openai-compatible/${Uri.encodeComponent(providerId)}',
    );
    final resp = await _authDelete(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur suppression serveur IA (${resp.statusCode}): ${resp.body}');
    }
  }

  Future<Map<String, dynamic>> testOpenAiCompatibleProvider(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/openai-compatible/test',
    );
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur test connexion (${resp.statusCode}): ${resp.body}');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  // ==================== DOCKER AUTO-DEPLOY (ADMIN) ====================

  Future<Map<String, dynamic>> getDockerCapabilities(
    UserSession session, {
    String dockerHost = '',
  }) async {
    final q = dockerHost.trim().isEmpty
        ? ''
        : '?docker_host=${Uri.encodeQueryComponent(dockerHost.trim())}';
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/capabilities$q',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur détection Docker (${resp.statusCode})');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> listDockerContainers(
    UserSession session, {
    String dockerHost = '',
  }) async {
    final q = dockerHost.trim().isEmpty
        ? ''
        : '?docker_host=${Uri.encodeQueryComponent(dockerHost.trim())}';
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/containers$q',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur liste conteneurs Docker (${resp.statusCode})');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> deployDockerServer(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/deploy',
    );
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      String detail = 'Erreur déploiement Docker (${resp.statusCode})';
      try {
        final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
        if (decoded['detail'] != null) detail = decoded['detail'].toString();
      } catch (_) {}
      throw Exception(detail);
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> deployDockerAuto(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/deploy/auto',
    );
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      String detail = 'Erreur déploiement auto Docker (${resp.statusCode})';
      try {
        final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
        if (decoded['detail'] != null) detail = decoded['detail'].toString();
      } catch (_) {}
      throw Exception(detail);
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> probeHuggingFaceModel(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/hf-probe',
    );
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      String detail = 'Erreur sonde Hugging Face (${resp.statusCode})';
      try {
        final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
        if (decoded['detail'] != null) detail = decoded['detail'].toString();
      } catch (_) {}
      throw Exception(detail);
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getDockerDeployJob(
    UserSession session,
    String jobId,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/jobs/${Uri.encodeComponent(jobId)}',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur suivi déploiement (${resp.statusCode})');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> startDockerContainer(
    UserSession session,
    String containerName,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/containers/${Uri.encodeComponent(containerName)}/start',
    );
    final resp = await _authPost(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur démarrage conteneur (${resp.statusCode}): ${resp.body}');
    }
  }

  Future<void> stopDockerContainer(
    UserSession session,
    String containerName,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/containers/${Uri.encodeComponent(containerName)}/stop',
    );
    final resp = await _authPost(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur arrêt conteneur (${resp.statusCode}): ${resp.body}');
    }
  }

  Future<void> removeDockerContainer(
    UserSession session,
    String containerName, {
    bool removeProvider = true,
  }) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/containers/${Uri.encodeComponent(containerName)}?remove_provider=$removeProvider',
    );
    final resp = await _authDelete(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur suppression conteneur (${resp.statusCode}): ${resp.body}');
    }
  }

  Future<List<String>> getDockerContainerLogs(
    UserSession session,
    String containerName, {
    int tail = 120,
  }) async {
    final uri = Uri.parse(
      '${session.serverUrl}/settings/providers/docker/containers/${Uri.encodeComponent(containerName)}/logs?tail=$tail',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur lecture logs (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as Map<String, dynamic>;
    return ((decoded['logs'] as List<dynamic>?) ?? const [])
        .map((e) => e.toString())
        .toList();
  }

  // ==================== PERSONA, RULES & COMMANDS ====================

  Future<List<PersonaFacetModel>> listPersonaFacets(
    UserSession session,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/persona/list');
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur chargement Persona (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(PersonaFacetModel.fromJson)
        .toList();
  }

  Future<PersonaFacetModel> createPersonaFacet(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/persona');
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur création facette Persona (${resp.statusCode}): ${resp.body}');
    }
    return PersonaFacetModel.fromJson(
      jsonDecode(resp.body) as Map<String, dynamic>,
    );
  }

  Future<PersonaFacetModel> updatePersonaFacet(
    UserSession session,
    String personaId,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/persona?persona_id=${Uri.encodeQueryComponent(personaId)}',
    );
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur modification facette Persona (${resp.statusCode}): ${resp.body}');
    }
    return PersonaFacetModel.fromJson(
      jsonDecode(resp.body) as Map<String, dynamic>,
    );
  }

  Future<void> deletePersonaFacet(
    UserSession session,
    String personaId,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/persona?persona_id=${Uri.encodeQueryComponent(personaId)}',
    );
    final resp = await _authDelete(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur suppression facette Persona (${resp.statusCode}): ${resp.body}');
    }
  }

  Future<List<RuleModel>> listRules(
    UserSession session, {
    bool onlyActive = false,
  }) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/rules/list?only_active=$onlyActive&include_global=true',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur chargement des règles (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(RuleModel.fromJson)
        .toList();
  }

  Future<RuleModel> createRule(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/rules');
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur création règle (${resp.statusCode}): ${resp.body}');
    }
    return RuleModel.fromJson(jsonDecode(resp.body) as Map<String, dynamic>);
  }

  Future<List<RuleModel>> importMarkdownRules(
    UserSession session,
    List<Map<String, String>> files, {
    bool isGlobal = false,
  }) async {
    final uri = Uri.parse('${session.serverUrl}/db/rules/import');
    final resp = await _authPost(
      session,
      uri,
      jsonPayload: {
        'files': files,
        'is_global': isGlobal,
        'overwrite_existing': true,
      },
    );
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur import Markdown règles (${resp.statusCode}): ${resp.body}');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(RuleModel.fromJson)
        .toList();
  }

  Future<RuleModel> updateRule(
    UserSession session,
    String ruleId,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/rules?rule_id=${Uri.encodeQueryComponent(ruleId)}',
    );
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur modification règle (${resp.statusCode}): ${resp.body}');
    }
    return RuleModel.fromJson(jsonDecode(resp.body) as Map<String, dynamic>);
  }

  Future<void> deleteRule(UserSession session, String ruleId) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/rules?rule_id=${Uri.encodeQueryComponent(ruleId)}',
    );
    final resp = await _authDelete(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur suppression règle (${resp.statusCode}): ${resp.body}');
    }
  }

  Future<List<CommandModel>> listCommands(
    UserSession session, {
    bool onlyActive = false,
  }) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/commands/list?only_active=$onlyActive&include_global=true',
    );
    final resp = await _authGet(session, uri);
    if (resp.statusCode != 200) {
      throw Exception('Erreur chargement des commandes (${resp.statusCode})');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(CommandModel.fromJson)
        .toList();
  }

  Future<CommandModel> createCommand(
    UserSession session,
    Map<String, dynamic> payload,
  ) async {
    final uri = Uri.parse('${session.serverUrl}/db/commands');
    final resp = await _authPost(session, uri, jsonPayload: payload);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur création commande (${resp.statusCode}): ${resp.body}');
    }
    return CommandModel.fromJson(jsonDecode(resp.body) as Map<String, dynamic>);
  }

  Future<List<CommandModel>> importMarkdownCommands(
    UserSession session,
    List<Map<String, String>> files, {
    bool isGlobal = false,
  }) async {
    final uri = Uri.parse('${session.serverUrl}/db/commands/import');
    final resp = await _authPost(
      session,
      uri,
      jsonPayload: {
        'files': files,
        'is_global': isGlobal,
        'overwrite_existing': true,
      },
    );
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur import Markdown commandes (${resp.statusCode}): ${resp.body}');
    }
    final decoded = jsonDecode(resp.body) as List<dynamic>;
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(CommandModel.fromJson)
        .toList();
  }

  Future<CommandModel> updateCommand(
    UserSession session,
    String commandId,
    Map<String, dynamic> patch,
  ) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/commands?command_id=${Uri.encodeQueryComponent(commandId)}',
    );
    final resp = await _authPatch(session, uri, patch);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur modification commande (${resp.statusCode}): ${resp.body}');
    }
    return CommandModel.fromJson(jsonDecode(resp.body) as Map<String, dynamic>);
  }

  Future<void> deleteCommand(UserSession session, String commandId) async {
    final uri = Uri.parse(
      '${session.serverUrl}/db/commands?command_id=${Uri.encodeQueryComponent(commandId)}',
    );
    final resp = await _authDelete(session, uri);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Erreur suppression commande (${resp.statusCode}): ${resp.body}');
    }
  }
}
