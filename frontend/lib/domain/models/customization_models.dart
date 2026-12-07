class PersonaFacetModel {
  const PersonaFacetModel({
    required this.id,
    required this.userId,
    required this.title,
    required this.items,
    required this.isCore,
    required this.hasEmbedding,
    this.embeddingModel,
  });

  final String id;
  final String userId;
  final String title;
  final List<String> items;
  final bool isCore;
  final bool hasEmbedding;
  final String? embeddingModel;

  factory PersonaFacetModel.fromJson(Map<String, dynamic> json) {
    final rawItems = (json['items'] as List<dynamic>?) ?? const [];
    return PersonaFacetModel(
      id: (json['id'] ?? '').toString(),
      userId: (json['user_id'] ?? '').toString(),
      title: (json['title'] ?? '').toString(),
      items: rawItems.map((e) => e.toString()).toList(),
      isCore: (json['is_core'] as bool?) ?? false,
      hasEmbedding: (json['has_embedding'] as bool?) ?? false,
      embeddingModel: json['embedding_model'] as String?,
    );
  }
}

class RuleModel {
  const RuleModel({
    required this.id,
    required this.userId,
    required this.isGlobal,
    required this.name,
    this.description,
    required this.content,
    required this.triggerMode,
    this.applicationRules,
    required this.filePatterns,
    required this.targetTasks,
    required this.hasEmbedding,
    this.embeddingModel,
    required this.isActive,
  });

  final String id;
  final String? userId;
  final bool isGlobal;
  final String name;
  final String? description;
  final String content;
  final String triggerMode; // 'always' | 'auto' | 'manual' | 'scoped'
  final String? applicationRules;
  final List<String> filePatterns;
  final List<String> targetTasks;
  final bool hasEmbedding;
  final String? embeddingModel;
  final bool isActive;

  factory RuleModel.fromJson(Map<String, dynamic> json) {
    final rawPatterns = (json['file_patterns'] as List<dynamic>?) ?? const [];
    final rawTasks = (json['target_tasks'] as List<dynamic>?) ?? const [];
    return RuleModel(
      id: (json['id'] ?? '').toString(),
      userId: json['user_id'] as String?,
      isGlobal: (json['is_global'] as bool?) ?? (json['user_id'] == null),
      name: (json['name'] ?? '').toString(),
      description: json['description'] as String?,
      content: (json['content'] ?? '').toString(),
      triggerMode: (json['trigger_mode'] ?? 'always').toString(),
      applicationRules: json['application_rules'] as String?,
      filePatterns: rawPatterns.map((e) => e.toString()).toList(),
      targetTasks: rawTasks.map((e) => e.toString()).toList(),
      hasEmbedding: (json['has_embedding'] as bool?) ?? false,
      embeddingModel: json['embedding_model'] as String?,
      isActive: (json['is_active'] as bool?) ?? true,
    );
  }
}

class CommandModel {
  const CommandModel({
    required this.id,
    required this.userId,
    required this.isGlobal,
    required this.name,
    this.description,
    required this.content,
    required this.isActive,
  });

  final String id;
  final String? userId;
  final bool isGlobal;
  final String name;
  final String? description;
  final String content;
  final bool isActive;

  bool get hasArgsPlaceholder => content.contains('{{args}}');

  factory CommandModel.fromJson(Map<String, dynamic> json) {
    return CommandModel(
      id: (json['id'] ?? '').toString(),
      userId: json['user_id'] as String?,
      isGlobal: (json['is_global'] as bool?) ?? (json['user_id'] == null),
      name: (json['name'] ?? '').toString(),
      description: json['description'] as String?,
      content: (json['content'] ?? '').toString(),
      isActive: (json['is_active'] as bool?) ?? true,
    );
  }
}
