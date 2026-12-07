import 'package:flutter/material.dart';

import '../../../data/services/ratatosk_api_client.dart';
import '../../../domain/models/app_theme_spec.dart';
import '../../../domain/models/customization_models.dart';
import '../../../domain/models/user_session.dart';
import '../l10n/locale_controller.dart';
import 'commands_tab_view.dart';
import 'persona_tab_view.dart';
import 'rules_tab_view.dart';

enum CustomizationSubTab {
  persona,
  rules,
  commands,
}

class CustomizationsSettingsPanel extends StatefulWidget {
  const CustomizationsSettingsPanel({
    super.key,
    required this.session,
    this.initialSubTab = CustomizationSubTab.rules,
  });

  final UserSession? session;
  final CustomizationSubTab initialSubTab;

  @override
  State<CustomizationsSettingsPanel> createState() =>
      _CustomizationsSettingsPanelState();
}

class _CustomizationsSettingsPanelState
    extends State<CustomizationsSettingsPanel> {
  final RatatoskApiClient _api = RatatoskApiClient();
  late CustomizationSubTab _activeTab = widget.initialSubTab;

  bool _isLoading = false;
  String? _statusMessage;
  bool _isError = false;

  List<PersonaFacetModel> _personaFacets = const [];
  List<RuleModel> _rules = const [];
  List<CommandModel> _commands = const [];

  bool get _isOnline =>
      widget.session != null && !widget.session!.isOfflineDemo;

  @override
  void initState() {
    super.initState();
    if (_isOnline) {
      _loadAll();
    }
  }

  void _setFeedback(String? message, {bool isError = false}) {
    if (!mounted) return;
    setState(() {
      _statusMessage = message;
      _isError = isError;
    });
  }

  Future<void> _loadAll() async {
    final session = widget.session;
    if (session == null || !_isOnline) return;
    setState(() {
      _isLoading = true;
      _statusMessage = null;
    });
    try {
      final results = await Future.wait([
        _api.listPersonaFacets(session),
        _api.listRules(session),
        _api.listCommands(session),
      ]);
      if (!mounted) return;
      setState(() {
        _personaFacets = results[0] as List<PersonaFacetModel>;
        _rules = results[1] as List<RuleModel>;
        _commands = results[2] as List<CommandModel>;
      });
    } catch (e) {
      _setFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    } finally {
      if (mounted) {
        setState(() => _isLoading = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final session = widget.session;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    l10n.custSectionTitle,
                    style: TextStyle(
                      color: spec.textColor,
                      fontSize: 21,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    l10n.custSectionSubtitle,
                    style: TextStyle(
                      color: spec.subtextColor,
                      fontSize: 13,
                    ),
                  ),
                ],
              ),
            ),
            if (_isOnline)
              IconButton(
                tooltip: l10n.commonRefresh,
                onPressed: _isLoading ? null : _loadAll,
                icon: _isLoading
                    ? SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: spec.accentColor,
                        ),
                      )
                    : Icon(
                        Icons.refresh_rounded,
                        color: spec.accentColor,
                        size: 20,
                      ),
              ),
          ],
        ),
        const SizedBox(height: 18),

        if (!_isOnline || session == null)
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: spec.headerColor.withValues(alpha: 0.55),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: spec.borderColor),
            ),
            child: Text(
              l10n.custOfflineNotice,
              style: TextStyle(color: spec.subtextColor, fontSize: 13),
            ),
          )
        else ...[
          _CustomizationTabStrip(
            activeTab: _activeTab,
            personaCount: _personaFacets.length,
            rulesCount: _rules.length,
            commandsCount: _commands.length,
            onSelect: (tab) => setState(() => _activeTab = tab),
          ),
          if (_statusMessage != null) ...[
            const SizedBox(height: 12),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: (_isError
                        ? const Color(0xFFEF4444)
                        : const Color(0xFF10B981))
                    .withValues(alpha: 0.14),
                borderRadius: BorderRadius.circular(10),
                border: Border.all(
                  color: (_isError
                          ? const Color(0xFFEF4444)
                          : const Color(0xFF10B981))
                      .withValues(alpha: 0.45),
                ),
              ),
              child: Text(
                _statusMessage!,
                style: TextStyle(
                  color: _isError
                      ? const Color(0xFFEF4444)
                      : const Color(0xFF10B981),
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ],
          const SizedBox(height: 16),
          switch (_activeTab) {
            CustomizationSubTab.persona => PersonaTabView(
                session: session,
                api: _api,
                facets: _personaFacets,
                onReload: _loadAll,
                onFeedback: _setFeedback,
              ),
            CustomizationSubTab.rules => RulesTabView(
                session: session,
                api: _api,
                rules: _rules,
                onReload: _loadAll,
                onFeedback: _setFeedback,
              ),
            CustomizationSubTab.commands => CommandsTabView(
                session: session,
                api: _api,
                commands: _commands,
                onReload: _loadAll,
                onFeedback: _setFeedback,
              ),
          },
        ],
      ],
    );
  }
}

class _CustomizationTabStrip extends StatelessWidget {
  const _CustomizationTabStrip({
    required this.activeTab,
    required this.personaCount,
    required this.rulesCount,
    required this.commandsCount,
    required this.onSelect,
  });

  final CustomizationSubTab activeTab;
  final int personaCount;
  final int rulesCount;
  final int commandsCount;
  final ValueChanged<CustomizationSubTab> onSelect;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final tabs = [
      (
        CustomizationSubTab.persona,
        Icons.psychology_alt_outlined,
        l10n.custTabPersona(personaCount),
      ),
      (
        CustomizationSubTab.rules,
        Icons.rule_folder_outlined,
        l10n.custTabRules(rulesCount),
      ),
      (
        CustomizationSubTab.commands,
        Icons.terminal_rounded,
        l10n.custTabCommands(commandsCount),
      ),
    ];

    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: tabs.map((item) {
        final selected = item.$1 == activeTab;
        return Material(
          color: selected
              ? spec.accentColor.withValues(alpha: 0.16)
              : spec.headerColor.withValues(alpha: 0.45),
          borderRadius: BorderRadius.circular(11),
          child: InkWell(
            borderRadius: BorderRadius.circular(11),
            onTap: () => onSelect(item.$1),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(11),
                border: Border.all(
                  color: selected
                      ? spec.accentColor.withValues(alpha: 0.6)
                      : spec.borderColor,
                ),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    item.$2,
                    size: 16,
                    color: selected ? spec.accentColor : spec.subtextColor,
                  ),
                  const SizedBox(width: 7),
                  Text(
                    item.$3,
                    style: TextStyle(
                      color: selected ? spec.textColor : spec.subtextColor,
                      fontSize: 12.5,
                      fontWeight: selected ? FontWeight.w700 : FontWeight.w600,
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      }).toList(),
    );
  }
}
