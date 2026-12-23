import 'chat_models.dart';

/// Canonical Ratatosk model tasks supported in `model.yaml`.
const List<String> kModelPreferenceTasks = [
  'text-generation',
  'text-to-image',
  'embeddings',
  'text-to-speech',
  'speech-to-text',
  'text-to-video',
  'text-to-music',
  'realtime-multimodal',
];

const Map<String, String> _kTaskAliases = {
  'text': 'text-generation',
  'chat': 'text-generation',
  'text-generation': 'text-generation',
  'image': 'text-to-image',
  'text-to-image': 'text-to-image',
  'embedding': 'embeddings',
  'embeddings': 'embeddings',
  'tts': 'text-to-speech',
  'audio': 'text-to-speech',
  'text-to-speech': 'text-to-speech',
  'stt': 'speech-to-text',
  'speech-to-text': 'speech-to-text',
  'video': 'text-to-video',
  'text-to-video': 'text-to-video',
  'music': 'text-to-music',
  'text-to-music': 'text-to-music',
  'live': 'realtime-multimodal',
  'realtime': 'realtime-multimodal',
  'realtime-multimodal': 'realtime-multimodal',
};

String normalizePreferenceTask(String raw) {
  final clean = raw.trim().toLowerCase();
  return _kTaskAliases[clean] ?? clean;
}

/// Live availability status of a user-configured preferred model in `model.yaml`.
enum ModelAvailabilityState {
  /// Available and active on a connected provider.
  active,

  /// Available on a connected provider, but deprecated / slated for retirement (⚠️).
  deprecated,

  /// No longer present on any connected provider (⛔) — NEVER auto-deleted from `model.yaml`!
  removed,
}

class ResolvedPreferredModel {
  const ResolvedPreferredModel({
    required this.modelId,
    required this.state,
    this.liveModel,
  });

  final String modelId;
  final ModelAvailabilityState state;
  final ChatModelOption? liveModel;

  String get displayName => liveModel?.displayName ?? modelId;
  bool get isSelectable => state != ModelAvailabilityState.removed;
}

/// Ordered per-task model preference structure represented by `model.yaml`.
///
/// Order inside each task's list is strictly preserved (#1 = preferred default).
class ModelPreferencesData {
  const ModelPreferencesData({
    this.version = 1,
    this.tasks = const {},
  });

  final int version;
  final Map<String, List<String>> tasks;

  List<String> modelsForTask(String task) {
    final norm = normalizePreferenceTask(task);
    return List.unmodifiable(tasks[norm] ?? const <String>[]);
  }

  bool containsModel(String task, String modelId) {
    final norm = normalizePreferenceTask(task);
    return (tasks[norm] ?? const <String>[]).contains(modelId);
  }

  bool get isEmpty => tasks.values.every((list) => list.isEmpty);

  ModelPreferencesData copyWithTaskList(String task, List<String> nextList) {
    final norm = normalizePreferenceTask(task);
    final deduped = <String>[];
    for (final id in nextList) {
      final clean = id.trim();
      if (clean.isNotEmpty && !deduped.contains(clean)) {
        deduped.add(clean);
      }
    }
    final nextTasks = <String, List<String>>{};
    for (final entry in tasks.entries) {
      nextTasks[entry.key] = List<String>.from(entry.value);
    }
    if (deduped.isEmpty) {
      nextTasks.remove(norm);
    } else {
      nextTasks[norm] = deduped;
    }
    return ModelPreferencesData(version: version, tasks: nextTasks);
  }

  /// Resolves every preferred entry for [task] against the live provider catalog,
  /// preserving exact user order and NEVER removing entries automatically.
  List<ResolvedPreferredModel> resolveForTask(
    String task,
    List<ChatModelOption> liveCatalog,
  ) {
    final preferredIds = modelsForTask(task);
    if (preferredIds.isEmpty) return const [];

    final byExactId = <String, ChatModelOption>{};
    final byBareLower = <String, ChatModelOption>{};
    for (final m in liveCatalog) {
      byExactId[m.id] = m;
      byBareLower[m.id.toLowerCase()] = m;
      if (m.id.contains('/')) {
        final bare = m.id.split('/').last.toLowerCase();
        byBareLower.putIfAbsent(bare, () => m);
      }
    }

    return preferredIds.map((id) {
      final match = byExactId[id] ?? byBareLower[id.toLowerCase()];
      if (match == null) {
        return ResolvedPreferredModel(
          modelId: id,
          state: ModelAvailabilityState.removed,
        );
      }
      return ResolvedPreferredModel(
        modelId: id,
        state: match.isDeprecated
            ? ModelAvailabilityState.deprecated
            : ModelAvailabilityState.active,
        liveModel: match,
      );
    }).toList();
  }
}

/// Parses a `model.yaml` document while preserving exact per-task model ordering.
///
/// Accepts both nested `tasks:\n  text-generation:\n    - model` and flat
/// `text-generation:\n  - model` layouts, comments, and quoted strings.
ModelPreferencesData parseModelPreferencesYaml(String raw) {
  var version = 1;
  final tasks = <String, List<String>>{};
  String? currentTask;
  var insideTasksBlock = false;
  int? tasksBlockIndent;

  for (final rawLine in raw.split('\n')) {
    final cleaned = _stripInlineComment(rawLine).trimRight();
    if (cleaned.trim().isEmpty) continue;

    final indent = cleaned.length - cleaned.trimLeft().length;
    final trimmed = cleaned.trim();

    if (indent == 0 && trimmed.startsWith('version:')) {
      final v = int.tryParse(trimmed.substring('version:'.length).trim());
      if (v != null && v > 0) version = v;
      insideTasksBlock = false;
      currentTask = null;
      continue;
    }

    if (trimmed == 'tasks:' || trimmed == 'tasks :') {
      insideTasksBlock = true;
      tasksBlockIndent = indent;
      currentTask = null;
      continue;
    }

    // List item under current task
    if (trimmed.startsWith('- ')) {
      final itemText = _unquoteYamlScalar(trimmed.substring(2).trim());
      if (currentTask != null && itemText.isNotEmpty) {
        final list = tasks.putIfAbsent(currentTask, () => <String>[]);
        if (!list.contains(itemText)) {
          list.add(itemText);
        }
      }
      continue;
    }

    // Task heading (e.g. `text-generation:` or `image:`)
    final colonIdx = trimmed.indexOf(':');
    if (colonIdx > 0) {
      if (insideTasksBlock &&
          tasksBlockIndent != null &&
          indent <= tasksBlockIndent) {
        insideTasksBlock = false;
      }
      final key = _unquoteYamlScalar(trimmed.substring(0, colonIdx).trim());
      final rest = trimmed.substring(colonIdx + 1).trim();
      final normTask = normalizePreferenceTask(key);
      if (normTask.isNotEmpty && normTask != 'version' && normTask != 'tasks') {
        currentTask = normTask;
        final list = tasks.putIfAbsent(normTask, () => <String>[]);
        // Optional inline flow list: `text-generation: [model-a, model-b]`
        if (rest.startsWith('[') && rest.endsWith(']')) {
          final inner = rest.substring(1, rest.length - 1);
          for (final part in inner.split(',')) {
            final item = _unquoteYamlScalar(part.trim());
            if (item.isNotEmpty && !list.contains(item)) {
              list.add(item);
            }
          }
        }
      }
    }
  }

  return ModelPreferencesData(version: version, tasks: tasks);
}

/// Serializes [ModelPreferencesData] into clean, human-editable `model.yaml`.
String serializeModelPreferencesYaml(ModelPreferencesData data) {
  final buf = StringBuffer()
    ..writeln('# Ratatosk — Preferred models per task (order is preserved)')
    ..writeln('version: ${data.version}')
    ..writeln('tasks:');

  final orderedKeys = <String>[
    for (final k in kModelPreferenceTasks)
      if ((data.tasks[k] ?? const []).isNotEmpty) k,
    for (final k in data.tasks.keys)
      if (!kModelPreferenceTasks.contains(k) &&
          (data.tasks[k] ?? const []).isNotEmpty)
        k,
  ];

  if (orderedKeys.isEmpty) {
    buf.writeln('  text-generation: []');
    return buf.toString();
  }

  for (final task in orderedKeys) {
    final models = data.tasks[task] ?? const <String>[];
    buf.writeln('  $task:');
    for (final id in models) {
      buf.writeln('    - ${_quoteYamlIfNeeded(id)}');
    }
  }
  return buf.toString();
}

String _stripInlineComment(String line) {
  var inSingle = false;
  var inDouble = false;
  for (var i = 0; i < line.length; i++) {
    final ch = line[i];
    if (ch == "'" && !inDouble) {
      inSingle = !inSingle;
    } else if (ch == '"' && !inSingle) {
      inDouble = !inDouble;
    } else if (ch == '#' && !inSingle && !inDouble) {
      if (i == 0 || line[i - 1] == ' ' || line[i - 1] == '\t') {
        return line.substring(0, i);
      }
    }
  }
  return line;
}

String _unquoteYamlScalar(String value) {
  if (value.length >= 2) {
    if ((value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'"))) {
      return value.substring(1, value.length - 1).trim();
    }
  }
  return value.trim();
}

String _quoteYamlIfNeeded(String scalar) {
  final needsQuotes =
      scalar.contains(':') ||
      scalar.contains('#') ||
      scalar.contains(' ') ||
      scalar.startsWith('[') ||
      scalar.startsWith('{') ||
      scalar.startsWith('"') ||
      scalar.startsWith("'");
  if (!needsQuotes) return scalar;
  final escaped = scalar.replaceAll('\\', '\\\\').replaceAll('"', '\\"');
  return '"$escaped"';
}
