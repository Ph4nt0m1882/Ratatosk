import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import '../../design_system/design_system.dart';
import 'command_registry.dart';

/// Top-anchored command palette (`Ctrl+K`) sliding cleanly from behind the shell bar
/// (Rule 1.1: zero harsh centered pop-in modal).
class CommandPaletteDrawer extends StatefulWidget {
  const CommandPaletteDrawer({
    super.key,
    required this.visible,
    required this.registry,
    required this.onClose,
    required this.searchHint,
    required this.emptyLabel,
  });

  final bool visible;
  final CommandRegistry registry;
  final VoidCallback onClose;
  final String searchHint;
  final String emptyLabel;

  @override
  State<CommandPaletteDrawer> createState() => _CommandPaletteDrawerState();
}

class _CommandPaletteDrawerState extends State<CommandPaletteDrawer> {
  final TextEditingController _ctrl = TextEditingController();
  final FocusNode _focusNode = FocusNode();
  final FocusNode _keyListenerFocusNode = FocusNode(skipTraversal: true);
  int _selectedIdx = 0;

  @override
  void didUpdateWidget(covariant CommandPaletteDrawer oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.visible && !oldWidget.visible) {
      _ctrl.clear();
      _selectedIdx = 0;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _focusNode.requestFocus();
      });
    }
  }

  @override
  void dispose() {
    _ctrl.dispose();
    _focusNode.dispose();
    _keyListenerFocusNode.dispose();
    super.dispose();
  }

  Future<void> _runSelected(List<AppCommand> matches) async {
    if (matches.isEmpty) return;
    final idx = _selectedIdx.clamp(0, matches.length - 1);
    final cmd = matches[idx];
    widget.onClose();
    await widget.registry.execute(cmd.id, actor: CommandActor.human);
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return DsSlideReveal(
      visible: widget.visible,
      fromTop: true,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 10),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: ListenableBuilder(
              listenable: widget.registry,
              builder: (context, _) {
                final matches = widget.registry.searchForPalette(_ctrl.text);
                return KeyboardListener(
                  focusNode: _keyListenerFocusNode,
                  onKeyEvent: (ev) {
                    if (ev is! KeyDownEvent) return;
                    if (ev.logicalKey == LogicalKeyboardKey.escape) {
                      widget.onClose();
                    } else if (ev.logicalKey == LogicalKeyboardKey.arrowDown &&
                        matches.isNotEmpty) {
                      setState(() {
                        _selectedIdx = (_selectedIdx + 1) % matches.length;
                      });
                    } else if (ev.logicalKey == LogicalKeyboardKey.arrowUp &&
                        matches.isNotEmpty) {
                      setState(() {
                        _selectedIdx =
                            (_selectedIdx - 1 + matches.length) % matches.length;
                      });
                    }
                  },
                  child: DsSurface(
                    radius: 18,
                    padding: const EdgeInsets.all(10),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        DsTextField(
                          controller: _ctrl,
                          focusNode: _focusNode,
                          hint: widget.searchHint,
                          prefixIcon: Icons.terminal_rounded,
                          onChanged: (_) => setState(() => _selectedIdx = 0),
                          onSubmitted: (_) => _runSelected(matches),
                          suffix: DsIconButton(
                            icon: Icons.close_rounded,
                            size: 16,
                            onPressed: widget.onClose,
                          ),
                        ),
                        const SizedBox(height: 8),
                        ConstrainedBox(
                          constraints: const BoxConstraints(maxHeight: 280),
                          child: matches.isEmpty
                              ? Padding(
                                  padding: const EdgeInsets.symmetric(vertical: 18),
                                  child: Text(
                                    widget.emptyLabel,
                                    style: TextStyle(
                                      color: spec.subtextColor,
                                      fontSize: 13,
                                    ),
                                  ),
                                )
                              : ListView.builder(
                                  shrinkWrap: true,
                                  itemCount: matches.length,
                                  itemBuilder: (context, i) {
                                    final cmd = matches[i];
                                    final selected = i == _selectedIdx;
                                    return _CommandRow(
                                      command: cmd,
                                      selected: selected,
                                      onTap: () => _runSelected([cmd]),
                                    );
                                  },
                                ),
                        ),
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
        ),
      ),
    );
  }
}

class _CommandRow extends StatefulWidget {
  const _CommandRow({
    required this.command,
    required this.selected,
    required this.onTap,
  });

  final AppCommand command;
  final bool selected;
  final VoidCallback onTap;

  @override
  State<_CommandRow> createState() => _CommandRowState();
}

class _CommandRowState extends State<_CommandRow> {
  bool _hovered = false;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final active = widget.selected || _hovered;
    return MouseRegion(
      cursor: SystemMouseCursors.click,
      onEnter: (_) => setState(() => _hovered = true),
      onExit: (_) => setState(() => _hovered = false),
      child: GestureDetector(
        onTap: widget.onTap,
        child: AnimatedContainer(
          duration: DsMotion.micro,
          margin: const EdgeInsets.symmetric(vertical: 2),
          padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 8),
          decoration: BoxDecoration(
            color: active
                ? spec.accentColor.withValues(alpha: 0.12)
                : Colors.transparent,
            borderRadius: BorderRadius.circular(11),
            border: Border.all(
              color: active
                  ? spec.accentColor.withValues(alpha: 0.35)
                  : Colors.transparent,
            ),
          ),
          child: Row(
            children: [
              Icon(
                widget.command.icon,
                size: 16,
                color: active ? spec.accentColor : spec.subtextColor,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      widget.command.title,
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    if (widget.command.subtitle != null)
                      Text(
                        widget.command.subtitle!,
                        style: TextStyle(
                          color: spec.subtextColor,
                          fontSize: 11.5,
                        ),
                      ),
                  ],
                ),
              ),
              Text(
                widget.command.category,
                style: TextStyle(color: spec.subtextColor, fontSize: 11),
              ),
              if (widget.command.shortcutLabel != null) ...[
                const SizedBox(width: 8),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                  decoration: BoxDecoration(
                    color: spec.headerColor,
                    borderRadius: BorderRadius.circular(6),
                    border: Border.all(color: spec.borderColor),
                  ),
                  child: Text(
                    widget.command.shortcutLabel!,
                    style: spec.tabular(
                      TextStyle(
                        color: spec.subtextColor,
                        fontSize: 10.5,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
