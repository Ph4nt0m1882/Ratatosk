import '../../../core/network/ratatosk_api_client.dart';

class ChatModelOption {
  const ChatModelOption({
    required this.id,
    required this.provider,
    required this.displayName,
    this.providerDisplayName,
    this.providerLogoSlug,
    this.category = 'general',
    this.tasks = const ['text-generation'],
    this.tier = 'standard',
    this.lifecycleStatus = 'active',
    this.deprecationNote,
    this.contextWindow,
    this.inputPricePer1m,
    this.outputPricePer1m,
    this.isRecommended = false,
    this.description,
    this.rank = 999,
  });

  final String id;
  final String provider;
  final String? providerDisplayName;
  final String? providerLogoSlug;
  final String displayName;
  final String category;
  final List<String> tasks;
  final String tier;
  final String lifecycleStatus;
  final String? deprecationNote;
  final int? contextWindow;
  final double? inputPricePer1m;
  final double? outputPricePer1m;
  final bool isRecommended;
  final String? description;
  final int rank;

  bool get isDeprecated =>
      lifecycleStatus == 'deprecated' || tier == 'legacy';

  String get effectiveProviderLabel =>
      (providerDisplayName != null && providerDisplayName!.trim().isNotEmpty)
          ? providerDisplayName!
          : provider;

  String get effectiveLogoSlug =>
      (providerLogoSlug != null && providerLogoSlug!.trim().isNotEmpty)
          ? providerLogoSlug!
          : provider;

  /// Brand logo slug for the model family itself (e.g. `gemini` for Gemini models,
  /// `gemma` for Gemma models, `claude`, `openai`, `mistral`, etc.).
  String get modelLogoSlug {
    final low = id.toLowerCase();
    if (low.contains('gemma')) return 'gemma';
    if (low.contains('gemini') ||
        low.contains('nano-banana') ||
        low.contains('imagen') ||
        low.contains('veo') ||
        low.contains('lyria')) {
      return 'gemini';
    }
    if (low.contains('claude')) return 'claude';
    if (low.contains('gpt') ||
        RegExp(r'(^|[/-])o[134]($|[/-])').hasMatch(low)) {
      return 'openai';
    }
    if (low.contains('mistral') ||
        low.contains('codestral') ||
        low.contains('pixtral')) {
      return 'mistral';
    }
    if (low.contains('deepseek')) return 'deepseek';
    if (low.contains('qwen')) return 'qwen';
    if (low.contains('llama')) return 'meta';
    if (low.contains('grok')) return 'grok';
    return effectiveLogoSlug;
  }

  /// Avoids cluttering the list when the provider description merely repeats the name.
  bool get hasDistinctDescription {
    final d = description?.trim() ?? '';
    if (d.isEmpty) return false;
    return d.toLowerCase() != displayName.trim().toLowerCase();
  }

  factory ChatModelOption.fromJson(Map<String, dynamic> json) {
    return ChatModelOption(
      id: (json['id'] ?? '').toString(),
      provider: (json['provider'] ?? 'unknown').toString(),
      providerDisplayName: json['provider_display_name']?.toString(),
      providerLogoSlug: json['provider_logo_slug']?.toString(),
      displayName: (json['display_name'] ?? json['id'] ?? '').toString(),
      category: (json['category'] ?? 'general').toString(),
      tasks: (json['tasks'] as List?)?.map((e) => e.toString()).toList() ??
          const ['text-generation'],
      tier: (json['tier'] ?? 'standard').toString(),
      lifecycleStatus: (json['lifecycle_status'] ?? 'active').toString(),
      deprecationNote: json['deprecation_note']?.toString(),
      contextWindow: (json['context_window'] as num?)?.toInt(),
      inputPricePer1m: (json['input_price_per_1m'] as num?)?.toDouble(),
      outputPricePer1m: (json['output_price_per_1m'] as num?)?.toDouble(),
      isRecommended: (json['is_recommended'] as bool?) ?? false,
      description: json['description']?.toString(),
      rank: (json['rank'] as num?)?.toInt() ?? 999,
    );
  }
}

class ConversationSummary {
  const ConversationSummary({
    required this.id,
    required this.title,
    required this.archived,
    required this.nbMessage,
    required this.totalCost,
    required this.currency,
    this.lastMessage,
  });

  final String id;
  final String title;
  final bool archived;
  final int nbMessage;
  final double totalCost;
  final String currency;
  final DateTime? lastMessage;

  factory ConversationSummary.fromJson(Map<String, dynamic> json) {
    return ConversationSummary(
      id: (json['id'] ?? '').toString(),
      title: (json['title'] ?? 'Nouvelle discussion').toString(),
      archived: (json['archived'] as bool?) ?? false,
      nbMessage: (json['nb_message'] as num?)?.toInt() ?? 0,
      totalCost: (json['total_cost'] as num?)?.toDouble() ?? 0.0,
      currency: (json['currency'] ?? 'USD').toString(),
      lastMessage: json['last_message'] != null
          ? DateTime.tryParse(json['last_message'].toString())
          : null,
    );
  }
}

class ChatAttachmentItem {
  const ChatAttachmentItem({
    required this.id,
    required this.filename,
    required this.mimeType,
    this.size = 0,
    this.isGenerated = false,
    this.cost,
    this.currency,
  });

  final String id;
  final String filename;
  final String mimeType;
  final int size;
  final bool isGenerated;
  final double? cost;
  final String? currency;

  bool get isImage => mimeType.startsWith('image/');

  factory ChatAttachmentItem.fromJson(Map<String, dynamic> json) {
    return ChatAttachmentItem(
      id: (json['id'] ?? '').toString(),
      filename: (json['filename'] ?? 'file').toString(),
      mimeType: (json['mime_type'] ?? 'application/octet-stream').toString(),
      size: (json['size'] as num?)?.toInt() ?? 0,
      isGenerated: (json['is_generated'] as bool?) ?? false,
      cost: (json['cost'] as num?)?.toDouble(),
      currency: json['currency']?.toString(),
    );
  }
}

class ChatToolActivity {
  ChatToolActivity({
    this.id,
    required this.name,
    this.args = const {},
    this.result,
    this.completed = false,
    this.blocked = false,
    this.hookMessage,
  });

  final String? id;
  final String name;
  final Map<String, dynamic> args;
  Map<String, dynamic>? result;
  bool completed;
  bool blocked;
  String? hookMessage;
}

class PendingHookConfirmation {
  PendingHookConfirmation({
    required this.confirmationId,
    required this.toolName,
    required this.hookName,
    required this.message,
    this.args = const {},
    this.resolved,
    this.resolving = false,
  });

  final String confirmationId;
  final String toolName;
  final String hookName;
  final String message;
  final Map<String, dynamic> args;
  bool? resolved; // null = pending, true = approved, false = denied
  bool resolving;
}

class ChatImageProgress {
  const ChatImageProgress({
    required this.step,
    required this.totalSteps,
    required this.progress,
    required this.model,
    this.status,
    this.previewBase64,
  });

  final int step;
  final int totalSteps;
  final double progress;
  final String model;
  final String? status;
  final String? previewBase64;
}

class ChatSourceRef {
  const ChatSourceRef({
    required this.kind,
    required this.title,
    this.url,
    this.score,
    this.documentId,
    this.attachmentId,
  });

  final String kind; // web | document | attachment
  final String title;
  final String? url;
  final double? score;
  final String? documentId;
  final String? attachmentId;

  factory ChatSourceRef.fromJson(Map<String, dynamic> json) {
    return ChatSourceRef(
      kind: (json['kind'] ?? 'web').toString(),
      title: (json['title'] ?? json['url'] ?? 'Source').toString(),
      url: json['url']?.toString(),
      score: (json['score'] as num?)?.toDouble(),
      documentId: json['document_id']?.toString(),
      attachmentId: json['attachment_id']?.toString(),
    );
  }
}

class ChatUsageInfo {
  const ChatUsageInfo({
    this.inputTokens = 0,
    this.outputTokens = 0,
    this.thoughtsTokens = 0,
    this.cost = 0.0,
    this.currency = 'USD',
  });

  final int inputTokens;
  final int outputTokens;
  final int thoughtsTokens;
  final double cost;
  final String currency;

  factory ChatUsageInfo.fromJson(Map<String, dynamic> json) {
    return ChatUsageInfo(
      inputTokens: (json['input_tokens'] as num?)?.toInt() ?? 0,
      outputTokens: (json['output_tokens'] as num?)?.toInt() ?? 0,
      thoughtsTokens: (json['thoughts_tokens'] as num?)?.toInt() ?? 0,
      cost: (json['cost'] as num?)?.toDouble() ?? 0.0,
      currency: (json['currency'] ?? 'USD').toString(),
    );
  }
}

class ComposerSuggestion {
  const ComposerSuggestion({
    required this.prefix, // '/' or '@'
    required this.slug,
    this.description,
  });

  final String prefix;
  final String slug;
  final String? description;
}

/// Live or persisted chat message holding frame-batched text & thinking streams
/// so streaming updates repaint only this bubble at 60fps without rebuilding the whole list.
class ChatMessageItem {
  ChatMessageItem({
    required this.id,
    required this.role,
    this.model = '',
    String initialText = '',
    String initialThinking = '',
    this.isStreaming = false,
    List<ChatAttachmentItem>? attachments,
    List<ChatToolActivity>? tools,
    List<PendingHookConfirmation>? confirmations,
    List<ChatSourceRef>? sources,
    this.imageProgress,
    this.usage,
    this.errorText,
    DateTime? createdAt,
  }) : textNotifier = FrameBatchedStringNotifier(initialText),
       thinkingNotifier = FrameBatchedStringNotifier(initialThinking),
       attachments = attachments ?? [],
       tools = tools ?? [],
       confirmations = confirmations ?? [],
       sources = sources ?? [],
       createdAt = createdAt ?? DateTime.now();

  String id;
  final String role; // user | assistant
  String model;
  final FrameBatchedStringNotifier textNotifier;
  final FrameBatchedStringNotifier thinkingNotifier;
  bool isStreaming;
  final List<ChatAttachmentItem> attachments;
  final List<ChatToolActivity> tools;
  final List<PendingHookConfirmation> confirmations;
  final List<ChatSourceRef> sources;
  ChatImageProgress? imageProgress;
  ChatUsageInfo? usage;
  String? errorText;
  DateTime createdAt;
  DateTime? thinkingStartedAt;
  Duration? thinkingDuration;

  bool get isUser => role == 'user';
  bool get hasThinking => thinkingNotifier.value.trim().isNotEmpty;

  void dispose() {
    textNotifier.dispose();
    thinkingNotifier.dispose();
  }

  factory ChatMessageItem.fromBackendJson(Map<String, dynamic> json) {
    final rawAtts = (json['attachments'] as List?) ?? const [];
    final rawParts = (json['parts'] as List?) ?? const [];
    final thinkingBuf = StringBuffer();
    final tools = <ChatToolActivity>[];
    final sources = <ChatSourceRef>[];

    for (final p in rawParts.whereType<Map<String, dynamic>>()) {
      final type = p['type']?.toString();
      if (type == 'thinking' && p['text'] != null) {
        thinkingBuf.write(p['text'].toString());
      } else if (type == 'tool_call') {
        tools.add(
          ChatToolActivity(
            id: p['id']?.toString(),
            name: (p['name'] ?? 'tool').toString(),
            args: (p['args'] as Map?)?.cast<String, dynamic>() ?? const {},
            completed: true,
          ),
        );
      } else if (type == 'sources' && p['items'] is List) {
        for (final s in (p['items'] as List).whereType<Map<String, dynamic>>()) {
          sources.add(ChatSourceRef.fromJson(s));
        }
      }
    }

    final rawUsage = json['usage'];
    return ChatMessageItem(
      id: (json['id'] ?? '').toString(),
      role: (json['role'] ?? 'assistant').toString(),
      model: (json['model'] ?? '').toString(),
      initialText: (json['content'] ?? '').toString(),
      initialThinking: thinkingBuf.toString(),
      attachments: [
        for (final a in rawAtts.whereType<Map<String, dynamic>>())
          ChatAttachmentItem.fromJson(a),
      ],
      tools: tools,
      sources: sources,
      usage: rawUsage is Map<String, dynamic>
          ? ChatUsageInfo.fromJson(rawUsage)
          : null,
      createdAt: json['created_at'] != null
          ? DateTime.tryParse(json['created_at'].toString()) ?? DateTime.now()
          : DateTime.now(),
    );
  }
}

String formatCurrencyCost(double cost, String currency) {
  final symbol = switch (currency.toUpperCase()) {
    'EUR' => '€',
    'GBP' => '£',
    'JPY' => '¥',
    _ => '\$',
  };
  if (cost <= 0) return '0,00 $symbol';
  if (cost < 0.01) return '${cost.toStringAsFixed(4)} $symbol';
  return '${cost.toStringAsFixed(3)} $symbol';
}
