import 'dart:async';

import 'package:flutter/foundation.dart';

import '../../../core/auth/session_controller.dart';
import '../../../core/commands/command_registry.dart';
import '../../../core/network/ratatosk_api_client.dart';
import '../models/chat_models.dart';
import '../models/model_preferences.dart';
import 'model_preferences_controller.dart';

/// Central Chat state controller orchestrating:
/// - Model catalog (`/chat/models`) + `model.yaml` per-task preferred models
/// - Conversations sidebar CRUD (`/db/conversations/*`)
/// - File uploads (`/db/attachments/upload`)
/// - `/` commands & `@` rules autocomplete (`/db/commands/list`, `/db/rules/list`)
/// - 60fps SSE streaming (`/chat/stream`) + interactive Hook confirmation (`/db/hooks/confirm/{id}`).
class ChatController extends ChangeNotifier {
  ChatController({
    required this.session,
    this.modelPreferences,
    this.commandRegistry,
  }) {
    session.addListener(_onSessionChanged);
    modelPreferences?.addListener(_onPreferencesChanged);
  }

  final SessionController session;
  final ModelPreferencesController? modelPreferences;
  final CommandRegistry? commandRegistry;
  bool _pendingNewConversation = false;

  List<ChatModelOption> _allModels = const [];
  List<ChatModelOption> _models = const [];
  String? _selectedModelId;
  List<ConversationSummary> _conversations = const [];
  String? _activeConversationId;
  String _activeConversationTitle = '';
  double _activeConversationCost = 0.0;
  String _activeCurrency = 'USD';

  final List<ChatMessageItem> _messages = [];
  final List<ChatAttachmentItem> _draftAttachments = [];
  List<ComposerSuggestion> _slashCommands = const [];
  List<ComposerSuggestion> _atRules = const [];

  // Composer options (beginner-friendly defaults, expandable inside DsLiningShell)
  String _searchMode = 'search'; // no_search | search | full_search
  String _historyMode = 'eco'; // eco | auto | full | none
  bool _enableBuiltinTools = true;
  double _temperature = 0.7;

  bool _loadingBootstrap = false;
  bool _loadingConversation = false;
  bool _uploadingAttachment = false;
  bool _streaming = false;
  String? _errorBanner;
  StreamSubscription<SseEventFrame>? _activeStreamSub;

  List<ChatModelOption> get allModels => _allModels;
  List<ChatModelOption> get models => _models;
  String? get selectedModelId => _selectedModelId;
  ChatModelOption? get selectedModel {
    if (_models.isEmpty) return null;
    for (final m in _models) {
      if (m.id == _selectedModelId) return m;
    }
    return _models.first;
  }

  List<ResolvedPreferredModel> get preferredChatModels {
    final prefs = modelPreferences;
    if (prefs == null) return const [];
    return prefs.data.resolveForTask('text-generation', _models);
  }

  void _onPreferencesChanged() {
    _ensureDefaultSelectedModel();
    notifyListeners();
  }

  void _ensureDefaultSelectedModel() {
    if (_selectedModelId != null &&
        _models.any((m) => m.id == _selectedModelId)) {
      return;
    }
    // Prefer #1 available model from user's `model.yaml` for text-generation
    for (final pref in preferredChatModels) {
      if (pref.isSelectable && pref.liveModel != null) {
        _selectedModelId = pref.liveModel!.id;
        return;
      }
    }
    _selectedModelId = _models.isNotEmpty ? _models.first.id : null;
  }

  List<ConversationSummary> get conversations => _conversations;
  String? get activeConversationId => _activeConversationId;
  String get activeConversationTitle => _activeConversationTitle;
  double get activeConversationCost => _activeConversationCost;
  String get activeCurrency => _activeCurrency;

  List<ChatMessageItem> get messages => List.unmodifiable(_messages);
  List<ChatAttachmentItem> get draftAttachments =>
      List.unmodifiable(_draftAttachments);
  List<ComposerSuggestion> get slashCommands => _slashCommands;
  List<ComposerSuggestion> get atRules => _atRules;

  String get searchMode => _searchMode;
  String get historyMode => _historyMode;
  bool get enableBuiltinTools => _enableBuiltinTools;
  double get temperature => _temperature;

  bool get isInConversation =>
      _activeConversationId != null || _messages.isNotEmpty;
  bool get isLoadingBootstrap => _loadingBootstrap;
  bool get isLoadingConversation => _loadingConversation;
  bool get isUploadingAttachment => _uploadingAttachment;
  bool get isStreaming => _streaming;
  String? get errorBanner => _errorBanner;

  void _onSessionChanged() {
    if (session.isAuthenticated && _models.isEmpty && !_loadingBootstrap) {
      bootstrap();
    } else if (!session.isAuthenticated) {
      stopStreaming();
      _clearMessages();
      _conversations = const [];
      _allModels = const [];
      _models = const [];
      _activeConversationId = null;
      _activeConversationTitle = '';
      notifyListeners();
    }
  }

  Future<void> bootstrap() async {
    if (!session.isAuthenticated) return;
    _loadingBootstrap = true;
    _errorBanner = null;
    notifyListeners();

    await Future.wait([
      refreshModels(),
      refreshConversations(),
      refreshComposerSuggestions(),
    ]);

    _loadingBootstrap = false;
    notifyListeners();
  }

  Future<void> refreshModels({bool forceRefresh = false}) async {
    if (!session.isAuthenticated) return;
    try {
      final raw = await session.api.getJson(
        '/chat/models',
        query: {if (forceRefresh) 'refresh': true},
      );
      if (raw is List) {
        final allParsed = raw
            .whereType<Map<String, dynamic>>()
            .map(ChatModelOption.fromJson)
            .toList()
          ..sort((a, b) {
            if (a.isRecommended != b.isRecommended) {
              return a.isRecommended ? -1 : 1;
            }
            return a.rank.compareTo(b.rank);
          });
        _allModels = allParsed;
        _models = allParsed
            .where((m) => m.tasks.contains('text-generation'))
            .toList();
        _ensureDefaultSelectedModel();
        notifyListeners();
      }
    } catch (e) {
      _errorBanner = e is RatatoskApiException ? e.message : e.toString();
      notifyListeners();
    }
  }

  Future<void> refreshConversations() async {
    if (!session.isAuthenticated) return;
    try {
      final raw = await session.api.getJson(
        '/db/conversations/list',
        query: {'only_not_archived': true},
      );
      if (raw is List) {
        _conversations = raw
            .whereType<Map<String, dynamic>>()
            .map(ConversationSummary.fromJson)
            .toList();
        notifyListeners();
      }
    } catch (_) {
      // Keep previous list calmly if transiently offline.
    }
  }

  Future<void> refreshComposerSuggestions() async {
    if (!session.isAuthenticated) return;
    try {
      final results = await Future.wait([
        session.api.getJson('/db/commands/list', query: {'only_active': true}),
        session.api.getJson('/db/rules/list', query: {'only_active': true}),
      ]);
      if (results[0] is List) {
        _slashCommands = (results[0] as List)
            .whereType<Map<String, dynamic>>()
            .map(
              (m) => ComposerSuggestion(
                prefix: '/',
                slug: (m['name'] ?? '').toString(),
                description: m['description']?.toString(),
              ),
            )
            .where((s) => s.slug.isNotEmpty)
            .toList();
      }
      if (results[1] is List) {
        _atRules = (results[1] as List)
            .whereType<Map<String, dynamic>>()
            .map(
              (m) => ComposerSuggestion(
                prefix: '@',
                slug: (m['name'] ?? '').toString(),
                description: m['description']?.toString(),
              ),
            )
            .where((s) => s.slug.isNotEmpty)
            .toList();
      }
      notifyListeners();
    } catch (_) {
      // Optional autocomplete catalogs; never block chat.
    }
  }

  void selectModel(String modelId) {
    if (_selectedModelId == modelId) return;
    _selectedModelId = modelId;
    notifyListeners();
  }

  void setSearchMode(String mode) {
    _searchMode = mode;
    notifyListeners();
  }

  void setHistoryMode(String mode) {
    _historyMode = mode;
    notifyListeners();
  }

  void setEnableBuiltinTools(bool value) {
    _enableBuiltinTools = value;
    notifyListeners();
  }

  void setTemperature(double value) {
    _temperature = value.clamp(0.0, 2.0);
    notifyListeners();
  }

  void clearError() {
    if (_errorBanner == null) return;
    _errorBanner = null;
    notifyListeners();
  }

  void startNewConversation() {
    stopStreaming();
    _clearMessages();
    _activeConversationId = null;
    _activeConversationTitle = '';
    _activeConversationCost = 0.0;
    _errorBanner = null;
    notifyListeners();
  }

  Future<void> openConversation(String conversationId) async {
    if (!session.isAuthenticated) return;
    stopStreaming();
    _loadingConversation = true;
    _activeConversationId = conversationId;
    _errorBanner = null;
    notifyListeners();

    try {
      final results = await Future.wait([
        session.api.getJson(
          '/db/conversations/manager',
          query: {'conversation_id': conversationId},
        ),
        session.api.getJson(
          '/db/conversations/messages',
          query: {'conversation_id': conversationId, 'nb_requested': 60},
        ),
      ]);

      final mgr = results[0];
      if (mgr is Map<String, dynamic>) {
        _activeConversationTitle = (mgr['title'] ?? '').toString();
        _activeConversationCost = (mgr['total_cost'] as num?)?.toDouble() ?? 0.0;
        _activeCurrency = (mgr['currency'] ?? 'USD').toString();
      }

      _clearMessages();
      final msgs = results[1];
      if (msgs is List) {
        for (final item in msgs.whereType<Map<String, dynamic>>()) {
          _messages.add(ChatMessageItem.fromBackendJson(item));
        }
      }
    } catch (e) {
      _errorBanner = e is RatatoskApiException ? e.message : e.toString();
    } finally {
      _loadingConversation = false;
      notifyListeners();
    }
  }

  Future<void> renameConversation(String conversationId, String newTitle) async {
    final trimmed = newTitle.trim();
    if (trimmed.isEmpty || !session.isAuthenticated) return;
    try {
      await session.api.patchJson(
        '/db/conversations',
        query: {'conversation_id': conversationId},
        body: {'title': trimmed, 'title_auto': false},
      );
      if (_activeConversationId == conversationId) {
        _activeConversationTitle = trimmed;
      }
      await refreshConversations();
    } catch (e) {
      _errorBanner = e is RatatoskApiException ? e.message : e.toString();
      notifyListeners();
    }
  }

  Future<void> deleteConversation(String conversationId) async {
    if (!session.isAuthenticated) return;
    try {
      await session.api.deleteJson(
        '/db/conversations',
        query: {'conversation_id': conversationId},
      );
      if (_activeConversationId == conversationId) {
        startNewConversation();
      }
      await refreshConversations();
    } catch (e) {
      _errorBanner = e is RatatoskApiException ? e.message : e.toString();
      notifyListeners();
    }
  }

  Future<void> uploadDraftFile({
    required String filename,
    required List<int> bytes,
  }) async {
    if (!session.isAuthenticated) return;
    _uploadingAttachment = true;
    _errorBanner = null;
    notifyListeners();
    try {
      final raw = await session.api.uploadMultipart(
        '/db/attachments/upload',
        fieldName: 'file',
        filename: filename,
        bytes: bytes,
      );
      if (raw is Map<String, dynamic>) {
        _draftAttachments.add(ChatAttachmentItem.fromJson(raw));
      }
    } catch (e) {
      _errorBanner = e is RatatoskApiException ? e.message : e.toString();
    } finally {
      _uploadingAttachment = false;
      notifyListeners();
    }
  }

  void removeDraftAttachment(String id) {
    _draftAttachments.removeWhere((a) => a.id == id);
    notifyListeners();
  }

  Future<void> resolveHookConfirmation(
    PendingHookConfirmation confirmation, {
    required bool approved,
  }) async {
    if (confirmation.resolving || confirmation.resolved != null) return;
    confirmation.resolving = true;
    notifyListeners();
    try {
      await session.api.postJson(
        '/db/hooks/confirm/${confirmation.confirmationId}',
        body: {'approved': approved},
      );
      confirmation.resolved = approved;
    } catch (e) {
      _errorBanner = e is RatatoskApiException ? e.message : e.toString();
    } finally {
      confirmation.resolving = false;
      notifyListeners();
    }
  }

  void stopStreaming() {
    _activeStreamSub?.cancel();
    _activeStreamSub = null;
    if (_streaming) {
      _streaming = false;
      if (_messages.isNotEmpty && _messages.last.isStreaming) {
        _messages.last.textNotifier.flush();
        _messages.last.thinkingNotifier.flush();
        _messages.last.isStreaming = false;
      }
      notifyListeners();
    }
  }

  Future<void> sendMessage(String rawText) async {
    final text = rawText.trim();
    if (text.isEmpty && _draftAttachments.isEmpty) return;
    if (_streaming) return;
    if (!session.isAuthenticated) {
      _errorBanner = 'Connecte-toi d\'abord à ton serveur Ratatosk.';
      notifyListeners();
      return;
    }

    final modelId = _selectedModelId ?? selectedModel?.id;
    if (modelId == null || modelId.isEmpty) {
      _errorBanner = 'Aucun modèle disponible sur le serveur.';
      notifyListeners();
      return;
    }

    _errorBanner = null;
    final attached = List<ChatAttachmentItem>.from(_draftAttachments);
    _draftAttachments.clear();

    final userMsg = ChatMessageItem(
      id: 'local_u_${DateTime.now().microsecondsSinceEpoch}',
      role: 'user',
      initialText: text,
      attachments: attached,
    );
    final assistantMsg = ChatMessageItem(
      id: 'local_a_${DateTime.now().microsecondsSinceEpoch}',
      role: 'assistant',
      model: modelId,
      isStreaming: true,
    );

    _messages.addAll([userMsg, assistantMsg]);
    _streaming = true;
    notifyListeners();

    final payload = <String, dynamic>{
      'model': modelId,
      'messages': [
        {
          'role': 'user',
          'content': text,
          'attachments': [
            for (final a in attached) {'id': a.id, 'filename': a.filename},
          ],
        },
      ],
      if (_activeConversationId != null)
        'conversation_id': _activeConversationId,
      'history_mode': _historyMode,
      'search_mode': _searchMode,
      'enable_builtin_tools': _enableBuiltinTools,
      'tool_discovery_mode': 'dynamic',
      if (commandRegistry != null)
        'client_tools': commandRegistry!.exportClientToolSpecs(),
      'temperature': _temperature,
    };

    try {
      final stream = session.api.streamSse('/chat/stream', body: payload);
      final completer = Completer<void>();

      _activeStreamSub = stream.listen(
        (frame) => _handleSseFrame(frame, userMsg, assistantMsg),
        onError: (Object err) {
          assistantMsg.errorText = err is RatatoskApiException
              ? err.message
              : err.toString();
          _finishStream(assistantMsg);
          if (!completer.isCompleted) completer.complete();
        },
        onDone: () {
          _finishStream(assistantMsg);
          if (!completer.isCompleted) completer.complete();
        },
        cancelOnError: true,
      );

      await completer.future;
    } catch (e) {
      assistantMsg.errorText = e is RatatoskApiException ? e.message : e.toString();
      _finishStream(assistantMsg);
    }
  }

  void _handleSseFrame(
    SseEventFrame frame,
    ChatMessageItem userMsg,
    ChatMessageItem assistantMsg,
  ) {
    final json = frame.tryDecodeJson();
    if (json == null) return;
    final type = (json['type'] ?? frame.event ?? '').toString();

    switch (type) {
      case 'thinking':
        final isFirstThought = assistantMsg.thinkingStartedAt == null;
        assistantMsg.thinkingStartedAt ??= DateTime.now();
        assistantMsg.thinkingNotifier.append((json['delta'] ?? '').toString());
        if (isFirstThought) notifyListeners();
      case 'text':
        if (assistantMsg.thinkingStartedAt != null &&
            assistantMsg.thinkingDuration == null) {
          assistantMsg.thinkingDuration =
              DateTime.now().difference(assistantMsg.thinkingStartedAt!);
          notifyListeners();
        }
        assistantMsg.textNotifier.append((json['delta'] ?? '').toString());
      case 'tool_call':
        assistantMsg.tools.add(
          ChatToolActivity(
            id: json['id']?.toString(),
            name: (json['name'] ?? 'tool').toString(),
            args: (json['args'] as Map?)?.cast<String, dynamic>() ?? const {},
          ),
        );
        notifyListeners();
      case 'tool_result':
        final callId = json['id']?.toString();
        final name = (json['name'] ?? '').toString();
        final target = assistantMsg.tools.lastWhere(
          (t) =>
              !t.completed &&
              ((callId != null && t.id == callId) || t.name == name),
          orElse: () {
            final added = ChatToolActivity(id: callId, name: name);
            assistantMsg.tools.add(added);
            return added;
          },
        );
        target.result = (json['result'] as Map?)?.cast<String, dynamic>() ?? const {};
        target.completed = true;
        notifyListeners();
      case 'hook':
        final action = (json['action'] ?? '').toString();
        if (action == 'block') {
          assistantMsg.tools.add(
            ChatToolActivity(
              name: (json['tool_name'] ?? 'tool').toString(),
              completed: true,
              blocked: true,
              hookMessage: json['message']?.toString(),
            ),
          );
          notifyListeners();
        }
      case 'tool_confirmation':
        assistantMsg.confirmations.add(
          PendingHookConfirmation(
            confirmationId: (json['confirmation_id'] ?? '').toString(),
            toolName: (json['tool_name'] ?? 'tool').toString(),
            hookName: (json['hook_name'] ?? 'Guardrail').toString(),
            message: (json['message'] ?? '').toString(),
            args: (json['args'] as Map?)?.cast<String, dynamic>() ?? const {},
          ),
        );
        notifyListeners();
      case 'client_tool_request':
        unawaited(_executeClientToolRequest(json));
      case 'image_progress':
        assistantMsg.imageProgress = ChatImageProgress(
          step: (json['step'] as num?)?.toInt() ?? 0,
          totalSteps: (json['total_steps'] as num?)?.toInt() ?? 1,
          progress: (json['progress'] as num?)?.toDouble() ?? 0.0,
          model: (json['model'] ?? '').toString(),
          status: json['status']?.toString(),
          previewBase64: json['preview_base64']?.toString(),
        );
        notifyListeners();
      case 'attachment':
        assistantMsg.imageProgress = null;
        assistantMsg.attachments.add(ChatAttachmentItem.fromJson(json));
        notifyListeners();
      case 'sources':
        final items = (json['items'] as List?) ?? const [];
        for (final s in items.whereType<Map<String, dynamic>>()) {
          assistantMsg.sources.add(ChatSourceRef.fromJson(s));
        }
        notifyListeners();
      case 'done':
        assistantMsg.textNotifier.flush();
        assistantMsg.thinkingNotifier.flush();
        assistantMsg.imageProgress = null;
        if (json['conversation_id'] != null) {
          _activeConversationId = json['conversation_id'].toString();
        }
        if (json['user_message_id'] != null) {
          userMsg.id = json['user_message_id'].toString();
        }
        if (json['assistant_message_id'] != null) {
          assistantMsg.id = json['assistant_message_id'].toString();
        }
        if (json['model'] != null) {
          assistantMsg.model = json['model'].toString();
        }
        if (json['usage'] is Map<String, dynamic>) {
          final usage = ChatUsageInfo.fromJson(
            json['usage'] as Map<String, dynamic>,
          );
          assistantMsg.usage = usage;
          _activeConversationCost += usage.cost;
          _activeCurrency = usage.currency;
        }
        refreshConversations();
        notifyListeners();
      case 'error':
        assistantMsg.errorText = (json['message'] ?? 'Stream error').toString();
        notifyListeners();
    }
  }

  void scheduleNewConversationAfterStream() {
    _pendingNewConversation = true;
  }

  Future<void> _executeClientToolRequest(Map<String, dynamic> json) async {
    final invocationId = (json['invocation_id'] ?? '').toString();
    final commandId = (json['command_id'] ?? '').toString();
    final args = (json['args'] as Map?)?.cast<String, dynamic>() ?? const {};
    if (invocationId.isEmpty) return;

    final registry = commandRegistry;
    if (registry == null) {
      await _postClientToolResult(
        invocationId,
        ok: false,
        error: 'Client command registry is unavailable.',
      );
      return;
    }

    try {
      final result = await registry.execute(
        commandId,
        args: args,
        actor: CommandActor.ai,
      );
      await _postClientToolResult(invocationId, ok: true, result: result);
    } catch (err) {
      await _postClientToolResult(
        invocationId,
        ok: false,
        error: err.toString(),
      );
    }
  }

  Future<void> _postClientToolResult(
    String invocationId, {
    required bool ok,
    dynamic result,
    String? error,
  }) async {
    try {
      await session.api.postJson(
        '/chat/client-tools/$invocationId/result',
        body: {
          'ok': ok,
          'result': ?result,
          'error': ?error,
        },
      );
    } catch (_) {
      // Ignore network race if stream was already aborted.
    }
  }

  void _finishStream(ChatMessageItem assistantMsg) {
    assistantMsg.textNotifier.flush();
    assistantMsg.thinkingNotifier.flush();
    assistantMsg.isStreaming = false;
    _streaming = false;
    _activeStreamSub = null;
    if (_pendingNewConversation) {
      _pendingNewConversation = false;
      _activeConversationId = null;
      _activeConversationTitle = '';
      _activeConversationCost = 0.0;
      _clearMessages();
    }
    notifyListeners();
  }

  void _clearMessages() {
    for (final m in _messages) {
      m.dispose();
    }
    _messages.clear();
  }

  @override
  void dispose() {
    session.removeListener(_onSessionChanged);
    modelPreferences?.removeListener(_onPreferencesChanged);
    _activeStreamSub?.cancel();
    _clearMessages();
    super.dispose();
  }
}
