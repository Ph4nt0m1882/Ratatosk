import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../motion/ds_motion.dart';
import '../primitives/ds_button.dart';
import '../primitives/ds_surface.dart';
import '../theme/app_theme_spec.dart';

/// Descriptor for a pane that can live inside the breathing multi-pane workspace.
class WorkspacePaneSpec {
  const WorkspacePaneSpec({
    required this.id,
    required this.title,
    required this.icon,
    required this.builder,
    this.detachable = true,
    this.closable = true,
    this.framedWhenSingle = false,
  });

  final String id;
  final String title;
  final IconData icon;
  final WidgetBuilder builder;
  final bool detachable;
  final bool closable;
  final bool framedWhenSingle;
}

/// Manages customizable open panes, drag-reordering, split ratios, and detachment
/// into secondary windows/tabs (Level 3.3).
class WorkspaceDockController extends ChangeNotifier {
  WorkspaceDockController({
    List<String> initialPaneIds = const [],
    this.storageKey = 'ds_workspace_layout_v1',
  }) : _openPaneIds = List<String>.from(initialPaneIds);

  final String storageKey;
  final List<String> _openPaneIds;
  final Set<String> _detachedPaneIds = {};
  final Map<String, double> _weights = {};

  List<String> get openPaneIds => List.unmodifiable(_openPaneIds);
  Set<String> get detachedPaneIds => Set.unmodifiable(_detachedPaneIds);

  double weightFor(String id) => (_weights[id] ?? 1.0).clamp(0.35, 3.0);

  bool isOpen(String id) => _openPaneIds.contains(id);
  bool isDetached(String id) => _detachedPaneIds.contains(id);

  Future<void> restore(Set<String> validIds) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(storageKey);
    if (raw == null || raw.isEmpty) return;
    try {
      final decoded = jsonDecode(raw) as Map<String, dynamic>;
      final savedIds = (decoded['open'] as List?)
              ?.whereType<String>()
              .where(validIds.contains)
              .toList() ??
          const [];
      if (savedIds.isNotEmpty) {
        _openPaneIds
          ..clear()
          ..addAll(savedIds);
      }
      final savedWeights = decoded['weights'];
      if (savedWeights is Map) {
        for (final entry in savedWeights.entries) {
          if (entry.key is String && entry.value is num) {
            _weights[entry.key as String] = (entry.value as num).toDouble();
          }
        }
      }
      notifyListeners();
    } catch (_) {
      // Ignore corrupt persisted layout safely.
    }
  }

  void openPane(String id, {bool split = false}) {
    _detachedPaneIds.remove(id);
    if (!split) {
      if (_openPaneIds.length == 1 && _openPaneIds.first == id) return;
      _openPaneIds
        ..clear()
        ..add(id);
    } else if (!_openPaneIds.contains(id)) {
      if (_openPaneIds.length >= 3) {
        _openPaneIds.removeAt(0);
      }
      _openPaneIds.add(id);
      _weights.putIfAbsent(id, () => 1.0);
    }
    notifyListeners();
    _save();
  }

  void closePane(String id) {
    if (_openPaneIds.length <= 1) return;
    _openPaneIds.remove(id);
    notifyListeners();
    _save();
  }

  void swapPanes(String fromId, String toId) {
    final fromIdx = _openPaneIds.indexOf(fromId);
    final toIdx = _openPaneIds.indexOf(toId);
    if (fromIdx < 0 || toIdx < 0 || fromIdx == toIdx) return;
    final item = _openPaneIds.removeAt(fromIdx);
    _openPaneIds.insert(toIdx, item);
    notifyListeners();
    _save();
  }

  void adjustSplit(String leftId, String rightId, double deltaFraction) {
    final left = weightFor(leftId);
    final right = weightFor(rightId);
    final sum = left + right;
    final nextLeft = (left + deltaFraction * sum).clamp(0.4, sum - 0.4);
    _weights[leftId] = nextLeft;
    _weights[rightId] = sum - nextLeft;
    notifyListeners();
  }

  void commitResize() => _save();

  void markDetached(String id) {
    _detachedPaneIds.add(id);
    if (_openPaneIds.length > 1) {
      _openPaneIds.remove(id);
    }
    notifyListeners();
    _save();
  }

  void reattachPane(String id) {
    _detachedPaneIds.remove(id);
    if (!_openPaneIds.contains(id)) {
      _openPaneIds.add(id);
    }
    notifyListeners();
    _save();
  }

  Future<void> _save() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(
      storageKey,
      jsonEncode({'open': _openPaneIds, 'weights': _weights}),
    );
  }
}

/// Renders open panes as breathing floating islands with draggable split dividers,
/// drag-and-drop reordering, and a detach-to-window hook.
class WorkspaceDockView extends StatelessWidget {
  const WorkspaceDockView({
    super.key,
    required this.controller,
    required this.registry,
    required this.onDetachPane,
    this.detachTooltip = 'Detach pane',
    this.closeTooltip = 'Close pane',
  });

  final WorkspaceDockController controller;
  final Map<String, WorkspacePaneSpec> registry;
  final ValueChanged<WorkspacePaneSpec> onDetachPane;
  final String detachTooltip;
  final String closeTooltip;

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: controller,
      builder: (context, _) {
        final active = controller.openPaneIds
            .map((id) => registry[id])
            .whereType<WorkspacePaneSpec>()
            .toList();
        if (active.isEmpty) return const SizedBox.shrink();

        return LayoutBuilder(
          builder: (context, constraints) {
            final isCompact = constraints.maxWidth < 760;
            if (isCompact || active.length == 1) {
              final single = active.last;
              if (active.length == 1 && !single.framedWhenSingle) {
                return single.builder(context);
              }
              return _buildIsland(
                context,
                single,
                showChrome: active.length > 1,
              );
            }

            final children = <Widget>[];
            for (var i = 0; i < active.length; i++) {
              final pane = active[i];
              final flex = (controller.weightFor(pane.id) * 1000).round();
              children.add(
                Expanded(
                  flex: flex,
                  child: _buildIsland(context, pane, showChrome: true),
                ),
              );
              if (i < active.length - 1) {
                final nextPane = active[i + 1];
                children.add(
                  _SplitResizeHandle(
                    onDragDelta: (dx) {
                      if (constraints.maxWidth <= 0) return;
                      controller.adjustSplit(
                        pane.id,
                        nextPane.id,
                        dx / constraints.maxWidth,
                      );
                    },
                    onDragEnd: controller.commitResize,
                  ),
                );
              }
            }
            return Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: children,
            );
          },
        );
      },
    );
  }

  Widget _buildIsland(
    BuildContext context,
    WorkspacePaneSpec pane, {
    required bool showChrome,
  }) {
    final spec = context.ds;
    return DragTarget<String>(
      onWillAcceptWithDetails: (d) => d.data != pane.id,
      onAcceptWithDetails: (d) => controller.swapPanes(d.data, pane.id),
      builder: (context, candidates, _) {
        final highlight = candidates.isNotEmpty;
        return DsSurface(
          padding: EdgeInsets.zero,
          borderColor: highlight ? spec.accentColor : null,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (showChrome)
                _PaneHeaderBar(
                  pane: pane,
                  detachTooltip: detachTooltip,
                  closeTooltip: closeTooltip,
                  canClose: pane.closable && controller.openPaneIds.length > 1,
                  onDetach: () => onDetachPane(pane),
                  onClose: () => controller.closePane(pane.id),
                ),
              Expanded(
                child: ClipRRect(
                  borderRadius: BorderRadius.vertical(
                    top: showChrome ? Radius.zero : const Radius.circular(21),
                    bottom: const Radius.circular(21),
                  ),
                  child: pane.builder(context),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _PaneHeaderBar extends StatelessWidget {
  const _PaneHeaderBar({
    required this.pane,
    required this.detachTooltip,
    required this.closeTooltip,
    required this.canClose,
    required this.onDetach,
    required this.onClose,
  });

  final WorkspacePaneSpec pane;
  final String detachTooltip;
  final String closeTooltip;
  final bool canClose;
  final VoidCallback onDetach;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final headerChip = Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(Icons.drag_indicator_rounded, size: 16, color: spec.subtextColor),
        const SizedBox(width: 6),
        Icon(pane.icon, size: 16, color: spec.accentColor),
        const SizedBox(width: 8),
        Text(
          pane.title,
          style: TextStyle(
            color: spec.textColor,
            fontSize: 13,
            fontWeight: FontWeight.w700,
          ),
        ),
      ],
    );

    return Container(
      padding: const EdgeInsets.fromLTRB(12, 6, 8, 6),
      decoration: BoxDecoration(
        color: spec.headerColor.withValues(alpha: 0.55),
        borderRadius: const BorderRadius.vertical(top: Radius.circular(21)),
        border: Border(bottom: BorderSide(color: spec.borderColor)),
      ),
      child: Row(
        children: [
          Draggable<String>(
            data: pane.id,
            feedback: Material(
              color: Colors.transparent,
              child: DsSurface(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                radius: 14,
                child: headerChip,
              ),
            ),
            child: MouseRegion(
              cursor: SystemMouseCursors.grab,
              child: headerChip,
            ),
          ),
          const Spacer(),
          if (pane.detachable)
            DsIconButton(
              icon: Icons.open_in_new_rounded,
              size: 16,
              tooltip: detachTooltip,
              onPressed: onDetach,
            ),
          if (canClose)
            DsIconButton(
              icon: Icons.close_rounded,
              size: 16,
              tooltip: closeTooltip,
              onPressed: onClose,
            ),
        ],
      ),
    );
  }
}

class _SplitResizeHandle extends StatefulWidget {
  const _SplitResizeHandle({
    required this.onDragDelta,
    required this.onDragEnd,
  });

  final ValueChanged<double> onDragDelta;
  final VoidCallback onDragEnd;

  @override
  State<_SplitResizeHandle> createState() => _SplitResizeHandleState();
}

class _SplitResizeHandleState extends State<_SplitResizeHandle> {
  bool _hovered = false;
  bool _dragging = false;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final active = _hovered || _dragging;
    return MouseRegion(
      cursor: SystemMouseCursors.resizeColumn,
      onEnter: (_) => setState(() => _hovered = true),
      onExit: (_) => setState(() => _hovered = false),
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onHorizontalDragStart: (_) => setState(() => _dragging = true),
        onHorizontalDragUpdate: (d) => widget.onDragDelta(d.delta.dx),
        onHorizontalDragEnd: (_) {
          setState(() => _dragging = false);
          widget.onDragEnd();
        },
        child: SizedBox(
          width: 14,
          child: Center(
            child: AnimatedContainer(
              duration: DsMotion.micro,
              width: active ? 4 : 2,
              height: active ? 64 : 34,
              decoration: BoxDecoration(
                color: active
                    ? spec.accentColor
                    : spec.borderColor.withValues(alpha: 0.7),
                borderRadius: BorderRadius.circular(999),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
