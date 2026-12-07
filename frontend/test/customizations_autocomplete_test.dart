import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ratatosk_frontend/domain/models/customization_models.dart';
import 'package:ratatosk_frontend/ui/features/chat/views/widgets/composer_autocomplete_popup.dart';

void main() {
  test('detectAutocompleteToken detects leading /commands and mid-text @rules',
      () {
    // 1. Slash command at message start
    final slash = detectAutocompleteToken(
      '/tran',
      const TextSelection.collapsed(offset: 5),
    );
    expect(slash, isNotNull);
    expect(slash!.kind, AutocompleteTriggerKind.slashCommand);
    expect(slash.query, 'tran');
    expect(slash.replaceStart, 0);
    expect(slash.replaceEnd, 5);

    // 2. Trailing space after /translate closes slash autocomplete
    final afterSlashSpace = detectAutocompleteToken(
      '/translate Bonjour',
      const TextSelection.collapsed(offset: 18),
    );
    expect(afterSlashSpace, isNull);

    // 3. @rule mention after text
    const msg = 'Peux-tu relire ce fichier @pir';
    final mention = detectAutocompleteToken(
      msg,
      const TextSelection.collapsed(offset: msg.length),
    );
    expect(mention, isNotNull);
    expect(mention!.kind, AutocompleteTriggerKind.ruleMention);
    expect(mention.query, 'pir');
    expect(mention.replaceStart, 26);
    expect(mention.replaceEnd, msg.length);
  });

  test(
      'buildAutocompleteSuggestions deduplicates personal /commands and prioritizes manual @rules',
      () {
    const commands = [
      CommandModel(
        id: 'g1',
        userId: null,
        isGlobal: true,
        name: 'translate',
        description: 'Global English translator',
        content: 'Translate to English: {{args}}',
        isActive: true,
      ),
      CommandModel(
        id: 'p1',
        userId: 'u1',
        isGlobal: false,
        name: 'translate',
        description: 'Personal Japanese translator',
        content: 'Translate to Japanese: {{args}}',
        isActive: true,
      ),
    ];

    const rules = [
      RuleModel(
        id: 'r1',
        userId: null,
        isGlobal: true,
        name: 'alpha-always',
        content: 'Always rule',
        triggerMode: 'always',
        filePatterns: [],
        targetTasks: [],
        hasEmbedding: false,
        isActive: true,
      ),
      RuleModel(
        id: 'r2',
        userId: 'u1',
        isGlobal: false,
        name: 'pirate-voice',
        content: 'Talk like a pirate',
        triggerMode: 'manual',
        filePatterns: [],
        targetTasks: [],
        hasEmbedding: false,
        isActive: true,
      ),
    ];

    final slashSuggestions = buildAutocompleteSuggestions(
      token: const ActiveAutocompleteToken(
        kind: AutocompleteTriggerKind.slashCommand,
        query: 'tr',
        replaceStart: 0,
        replaceEnd: 3,
      ),
      commands: commands,
      rules: rules,
    );
    expect(slashSuggestions.length, 1);
    expect(slashSuggestions.first.isGlobal, isFalse);
    expect(slashSuggestions.first.subtitle, 'Personal Japanese translator');
    expect(slashSuggestions.first.badgeLabel, '{{args}}');

    final ruleSuggestions = buildAutocompleteSuggestions(
      token: const ActiveAutocompleteToken(
        kind: AutocompleteTriggerKind.ruleMention,
        query: '',
        replaceStart: 0,
        replaceEnd: 1,
      ),
      commands: commands,
      rules: rules,
    );
    expect(ruleSuggestions.length, 2);
    expect(ruleSuggestions.first.slug, 'pirate-voice');
    expect(ruleSuggestions.last.slug, 'alpha-always');
  });
}
