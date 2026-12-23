import 'package:material_ui/material_ui.dart';

import '../../../core/l10n/locale_controller.dart';
import '../../../design_system/design_system.dart';

/// Complete 6 + 4 + Custom Theme Studio built purely with Design System primitives
/// (inline slide-open custom theme editor, inline delete confirmation — zero popups!).
class ThemeStudioView extends StatefulWidget {
  const ThemeStudioView({
    super.key,
    required this.themeController,
  });

  final ThemeController themeController;

  @override
  State<ThemeStudioView> createState() => _ThemeStudioViewState();
}

class _ThemeStudioViewState extends State<ThemeStudioView> {
  static const _accentPresets = <Color>[
    Color(0xFF0284C7),
    Color(0xFF2E7D32),
    Color(0xFFB91C1C),
    Color(0xFF7C3AED),
    Color(0xFFD97706),
    Color(0xFF0D9488),
    Color(0xFFDB2777),
  ];

  static const _darkBgPresets = <Color>[
    Color(0xFF0B1322),
    Color(0xFF0B080C),
    Color(0xFF090D12),
    Color(0xFF101318),
    Color(0xFF0B1412),
  ];

  static const _lightBgPresets = <Color>[
    Color(0xFFF6F8FB),
    Color(0xFFF2F7F1),
    Color(0xFFFAF6F0),
    Color(0xFFF5F3FF),
  ];

  bool _creatingCustom = false;
  final TextEditingController _nameCtrl = TextEditingController();
  bool _draftDark = true;
  Color _draftAccent = _accentPresets[3];
  Color _draftBackground = _darkBgPresets[0];

  @override
  void dispose() {
    _nameCtrl.dispose();
    super.dispose();
  }

  Future<void> _saveDraft() async {
    final name = _nameCtrl.text.trim();
    if (name.isEmpty) return;

    final surface = _draftDark
        ? Color.lerp(_draftBackground, Colors.white, 0.06)!
        : Colors.white;
    final header = _draftDark
        ? Color.lerp(_draftBackground, Colors.white, 0.11)!
        : Color.lerp(_draftBackground, Colors.black, 0.04)!;
    final border = _draftDark
        ? Color.lerp(_draftBackground, Colors.white, 0.18)!
        : Color.lerp(_draftBackground, Colors.black, 0.12)!;

    final custom = AppThemeSpec(
      id: 'custom_${DateTime.now().millisecondsSinceEpoch}',
      name: name,
      subtitle: _draftDark ? 'Custom · Dark' : 'Custom · Light',
      category: ThemeCategory.custom,
      brightness: _draftDark ? Brightness.dark : Brightness.light,
      backgroundColor: _draftBackground,
      surfaceColor: surface,
      headerColor: header,
      textColor: _draftDark ? const Color(0xFFF1F5F9) : const Color(0xFF0F172A),
      subtextColor:
          _draftDark ? const Color(0xFF94A3B8) : const Color(0xFF64748B),
      accentColor: _draftAccent,
      borderColor: border,
    );

    await widget.themeController.upsertCustomTheme(custom, activate: true);
    if (!mounted) return;
    _nameCtrl.clear();
    setState(() => _creatingCustom = false);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return ListenableBuilder(
      listenable: widget.themeController,
      builder: (context, _) {
        final activeId = widget.themeController.activeThemeId;
        final bgChoices = _draftDark ? _darkBgPresets : _lightBgPresets;

        return SingleChildScrollView(
          padding: const EdgeInsets.all(20),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              DsSectionHeader(
                title: l10n.themeStudioTitle,
                subtitle: l10n.themeStudioSubtitle,
                trailing: DsButton(
                  label: _creatingCustom
                      ? l10n.themeCancel
                      : l10n.themeCreateCustom,
                  icon: _creatingCustom
                      ? Icons.close_rounded
                      : Icons.palette_outlined,
                  variant: _creatingCustom
                      ? DsButtonVariant.secondary
                      : DsButtonVariant.primary,
                  compact: true,
                  onPressed: () =>
                      setState(() => _creatingCustom = !_creatingCustom),
                ),
              ),
              DsSlideReveal(
                visible: _creatingCustom,
                fromTop: true,
                child: Padding(
                  padding: const EdgeInsets.only(top: 14),
                  child: DsSurface(
                    useHeaderFill: true,
                    elevated: false,
                    radius: 18,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Expanded(
                              child: DsTextField(
                                controller: _nameCtrl,
                                label: l10n.themeNameLabel,
                                hint: l10n.themeNameHint,
                                onSubmitted: (_) => _saveDraft(),
                              ),
                            ),
                            const SizedBox(width: 16),
                            Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  l10n.themeDarkMode,
                                  style: TextStyle(
                                    color: context.ds.subtextColor,
                                    fontSize: 12,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                                const SizedBox(height: 8),
                                DsSwitch(
                                  value: _draftDark,
                                  onChanged: (v) => setState(() {
                                    _draftDark = v;
                                    _draftBackground = v
                                        ? _darkBgPresets.first
                                        : _lightBgPresets.first;
                                  }),
                                ),
                              ],
                            ),
                          ],
                        ),
                        const SizedBox(height: 14),
                        _ColorRow(
                          label: l10n.themeAccentLabel,
                          colors: _accentPresets,
                          selected: _draftAccent,
                          onSelect: (c) => setState(() => _draftAccent = c),
                        ),
                        const SizedBox(height: 12),
                        _ColorRow(
                          label: l10n.themeBackgroundLabel,
                          colors: bgChoices,
                          selected: _draftBackground,
                          onSelect: (c) => setState(() => _draftBackground = c),
                        ),
                        const SizedBox(height: 14),
                        Align(
                          alignment: Alignment.centerRight,
                          child: DsButton(
                            label: l10n.themeSave,
                            feedbackLabel: l10n.themeSaved,
                            icon: Icons.check_rounded,
                            variant: DsButtonVariant.primary,
                            onPressed: _saveDraft,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 20),
              DsSectionHeader(title: l10n.themeSectionSystem),
              const SizedBox(height: 10),
              _ThemeGrid(
                themes: widget.themeController.systemThemes,
                activeId: activeId,
                onSelect: widget.themeController.selectTheme,
              ),
              const SizedBox(height: 20),
              DsSectionHeader(title: l10n.themeSectionAccessibility),
              const SizedBox(height: 10),
              _ThemeGrid(
                themes: widget.themeController.accessibilityThemes,
                activeId: activeId,
                onSelect: widget.themeController.selectTheme,
              ),
              if (widget.themeController.customThemes.isNotEmpty) ...[
                const SizedBox(height: 20),
                DsSectionHeader(title: l10n.themeSectionCustom),
                const SizedBox(height: 10),
                _ThemeGrid(
                  themes: widget.themeController.customThemes,
                  activeId: activeId,
                  onSelect: widget.themeController.selectTheme,
                  onDelete: widget.themeController.deleteCustomTheme,
                  deleteLabel: l10n.themeDelete,
                  confirmDeleteLabel: l10n.themeConfirmDelete,
                ),
              ],
            ],
          ),
        );
      },
    );
  }
}

class _ColorRow extends StatelessWidget {
  const _ColorRow({
    required this.label,
    required this.colors,
    required this.selected,
    required this.onSelect,
  });

  final String label;
  final List<Color> colors;
  final Color selected;
  final ValueChanged<Color> onSelect;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return Row(
      children: [
        SizedBox(
          width: 120,
          child: Text(
            label,
            style: TextStyle(
              color: spec.subtextColor,
              fontSize: 12,
              fontWeight: FontWeight.w600,
            ),
          ),
        ),
        Expanded(
          child: Wrap(
            spacing: 8,
            runSpacing: 8,
            children: colors.map((color) {
              final active = color.toARGB32() == selected.toARGB32();
              return GestureDetector(
                onTap: () => onSelect(color),
                child: MouseRegion(
                  cursor: SystemMouseCursors.click,
                  child: AnimatedContainer(
                    duration: DsMotion.micro,
                    width: 28,
                    height: 28,
                    decoration: BoxDecoration(
                      color: color,
                      shape: BoxShape.circle,
                      border: Border.all(
                        color: active ? spec.textColor : spec.borderColor,
                        width: active ? 2.5 : 1.0,
                      ),
                    ),
                  ),
                ),
              );
            }).toList(),
          ),
        ),
      ],
    );
  }
}

class _ThemeGrid extends StatelessWidget {
  const _ThemeGrid({
    required this.themes,
    required this.activeId,
    required this.onSelect,
    this.onDelete,
    this.deleteLabel = 'Delete',
    this.confirmDeleteLabel = 'Confirm?',
  });

  final List<AppThemeSpec> themes;
  final String activeId;
  final ValueChanged<String> onSelect;
  final ValueChanged<String>? onDelete;
  final String deleteLabel;
  final String confirmDeleteLabel;

  @override
  Widget build(BuildContext context) {
    return Wrap(
      spacing: 12,
      runSpacing: 12,
      children: themes.map((t) {
        final selected = t.id == activeId;
        return SizedBox(
          width: 224,
          child: GestureDetector(
            onTap: () => onSelect(t.id),
            child: MouseRegion(
              cursor: SystemMouseCursors.click,
              child: AnimatedContainer(
                duration: DsMotion.micro,
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: t.backgroundColor,
                  borderRadius: BorderRadius.circular(18),
                  border: Border.all(
                    color: selected ? t.accentColor : t.borderColor,
                    width: selected ? 2.2 : 1.0,
                  ),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    // Mini floating-island preview
                    Container(
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        color: t.surfaceColor,
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: t.borderColor),
                      ),
                      child: Row(
                        children: [
                          Container(
                            width: 14,
                            height: 14,
                            decoration: BoxDecoration(
                              color: t.accentColor,
                              shape: BoxShape.circle,
                            ),
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Container(
                              height: 8,
                              decoration: BoxDecoration(
                                color: t.textColor.withValues(alpha: 0.22),
                                borderRadius: BorderRadius.circular(999),
                              ),
                            ),
                          ),
                          if (selected) ...[
                            const SizedBox(width: 6),
                            Icon(
                              Icons.check_circle_rounded,
                              size: 16,
                              color: t.accentColor,
                            ),
                          ],
                        ],
                      ),
                    ),
                    const SizedBox(height: 10),
                    Text(
                      t.name,
                      style: TextStyle(
                        color: t.textColor,
                        fontSize: 13.5,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    if (t.subtitle != null)
                      Text(
                        t.subtitle!,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(color: t.subtextColor, fontSize: 11.5),
                      ),
                    if (onDelete != null) ...[
                      const SizedBox(height: 8),
                      DsInlineConfirmButton(
                        label: deleteLabel,
                        confirmLabel: confirmDeleteLabel,
                        onConfirmed: () => onDelete!(t.id),
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ),
        );
      }).toList(),
    );
  }
}
