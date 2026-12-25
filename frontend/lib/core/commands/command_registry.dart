import 'dart:async';

import 'package:material_ui/material_ui.dart';

/// Controls whether a command is revealed to the AI ("Elephant / Kornak" rule 2.7).
enum CommandVisibility {
  /// Visible to humans and advertised to the AI.
  exposed,

  /// Executable by humans and by the AI only if explicitly unlocked — hidden from AI by default.
  kornak,

  /// Human-only command; AI invocation is always refused.
  locked,
}

enum CommandActor { human, ai, system }

typedef AppCommandHandler = FutureOr<dynamic> Function(Map<String, dynamic> args);

class AppCommand {
  const AppCommand({
    required this.id,
    required this.title,
    required this.category,
    required this.icon,
    required this.handler,
    this.subtitle,
    this.aiDescription,
    this.parametersSchema,
    this.shortcutLabel,
    this.visibility = CommandVisibility.kornak,
    this.hiddenFromPalette = false,
  });

  final String id;
  final String title;
  final String category;
  final IconData icon;
  final AppCommandHandler handler;
  final String? subtitle;
  final String? aiDescription;
  final Map<String, dynamic>? parametersSchema;
  final String? shortcutLabel;
  final CommandVisibility visibility;

  /// If true, only surfaces when the user types its exact command id (great for Easter Eggs).
  final bool hiddenFromPalette;

  Map<String, dynamic> toClientToolSpec() => {
        'command_id': id,
        'description': (aiDescription ??
                (subtitle != null && subtitle!.isNotEmpty
                    ? '$title — $subtitle'
                    : title))
            .trim(),
        'category': category,
        'parameters_schema': parametersSchema ??
            const <String, dynamic>{
              'type': 'object',
              'properties': <String, dynamic>{},
            },
      };
}

class CommandExecutionException implements Exception {
  const CommandExecutionException(this.message);
  final String message;

  @override
  String toString() => message;
}

/// VS Code-inspired central Command Registry enforcing the "Elephant / Kornak" principle:
/// Every UI action, shortcut, palette entry, mod, and AI tool calls the exact same command,
/// while AI discovery stays strictly bounded to exposed/unlocked commands with anti-loop protection.
class CommandRegistry extends ChangeNotifier {
  CommandRegistry({this.maxExecutionDepth = 8});

  final int maxExecutionDepth;
  final Map<String, AppCommand> _commands = {};
  int _activeDepth = 0;

  List<AppCommand> get allCommands => List.unmodifiable(_commands.values);

  void register(AppCommand command) {
    _commands[command.id] = command;
    notifyListeners();
  }

  void registerAll(Iterable<AppCommand> commands) {
    for (final cmd in commands) {
      _commands[cmd.id] = cmd;
    }
    notifyListeners();
  }

  void unregister(String id) {
    if (_commands.remove(id) != null) {
      notifyListeners();
    }
  }

  AppCommand? get(String id) => _commands[id];

  /// Commands advertised to the AI model (Kornak rule: hidden unless exposed or unlocked).
  List<AppCommand> listForAi({Set<String> unlockedKornakIds = const {}}) {
    return _commands.values.where((c) {
      if (c.visibility == CommandVisibility.exposed) return true;
      if (c.visibility == CommandVisibility.kornak &&
          unlockedKornakIds.contains(c.id)) {
        return true;
      }
      return false;
    }).toList();
  }

  /// Export AI-visible commands as backend `ClientToolSpec` JSON objects for Dynamic Tool Discovery.
  List<Map<String, dynamic>> exportClientToolSpecs({
    Set<String> unlockedKornakIds = const {},
  }) {
    return [
      for (final c in listForAi(unlockedKornakIds: unlockedKornakIds))
        c.toClientToolSpec(),
    ];
  }

  /// Commands searchable by a human in the `Ctrl+K` palette.
  List<AppCommand> searchForPalette(String query) {
    final q = query.trim().toLowerCase();
    return _commands.values.where((c) {
      if (c.hiddenFromPalette) {
        return q.isNotEmpty && c.id.toLowerCase() == q;
      }
      if (q.isEmpty) return true;
      return c.id.toLowerCase().contains(q) ||
          c.title.toLowerCase().contains(q) ||
          c.category.toLowerCase().contains(q) ||
          (c.subtitle?.toLowerCase().contains(q) ?? false);
    }).toList();
  }

  /// Execute a registered command with visibility & recursion guards.
  Future<dynamic> execute(
    String id, {
    Map<String, dynamic> args = const {},
    CommandActor actor = CommandActor.human,
    Set<String> unlockedKornakIds = const {},
  }) async {
    final cmd = _commands[id];
    if (cmd == null) {
      throw CommandExecutionException('Unknown command "$id".');
    }
    if (actor == CommandActor.ai) {
      if (cmd.visibility == CommandVisibility.locked) {
        throw CommandExecutionException(
          'Command "$id" is locked for AI invocation.',
        );
      }
      if (cmd.visibility == CommandVisibility.kornak &&
          !unlockedKornakIds.contains(id)) {
        throw CommandExecutionException(
          'Command "$id" is hidden from AI (Kornak guard).',
        );
      }
    }
    if (_activeDepth >= maxExecutionDepth) {
      throw CommandExecutionException(
        'Maximum command recursion depth ($maxExecutionDepth) reached for "$id".',
      );
    }

    _activeDepth++;
    try {
      return await cmd.handler(args);
    } finally {
      _activeDepth--;
    }
  }
}
