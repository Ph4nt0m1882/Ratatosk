import 'package:flutter/material.dart';

import '../../../../../domain/models/app_theme_spec.dart';
import '../../../../../domain/models/chat_models.dart';
import '../../../../../domain/models/instant_context_config.dart';
import '../../../../core/l10n/locale_controller.dart';
import '../../view_models/chat_view_model.dart';
import 'signals_detail_panels.dart';

class ComposerSignalsLining extends StatefulWidget {
  const ComposerSignalsLining({
    super.key,
    required this.viewModel,
    required this.showLining,
    required this.isFocused,
    required this.innerComposer,
    this.onPickAttachment,
  });

  final ChatViewModel viewModel;
  final bool showLining;
  final bool isFocused;
  final Widget innerComposer;
  final VoidCallback? onPickAttachment;

  @override
  State<ComposerSignalsLining> createState() => _ComposerSignalsLiningState();
}

class _ComposerSignalsLiningState extends State<ComposerSignalsLining> {
  bool _isExpanded = false;
  SignalSection _selectedSection = SignalSection.location;

  @override
  void didUpdateWidget(covariant ComposerSignalsLining oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!widget.showLining && _isExpanded) {
      _isExpanded = false;
    }
  }

  void _openSection(SignalSection section) {
    setState(() {
      _selectedSection = section;
      _isExpanded = true;
    });
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final activeLining = widget.showLining || _isExpanded;
    final windowHeight = MediaQuery.sizeOf(context).height;
    final expandedHeight = (windowHeight * 0.46).clamp(250.0, 460.0);

    return AnimatedContainer(
      duration: const Duration(milliseconds: 200),
      curve: Curves.easeOutCubic,
      padding: activeLining
          ? const EdgeInsets.fromLTRB(5, 6, 5, 5)
          : EdgeInsets.zero,
      decoration: BoxDecoration(
        color: activeLining
            ? spec.headerColor.withValues(alpha: 0.88)
            : Colors.transparent,
        borderRadius: BorderRadius.circular(activeLining ? 28 : 24),
        border: activeLining
            ? Border.all(
                color: widget.isFocused
                    ? spec.accentColor.withValues(alpha: 0.55)
                    : spec.borderColor,
                width: 1.0,
              )
            : null,
        boxShadow: activeLining
            ? [
                BoxShadow(
                  color: Colors.black.withValues(alpha: 0.14),
                  blurRadius: 20,
                  offset: const Offset(0, 6),
                ),
              ]
            : const [],
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          AnimatedSize(
            duration: const Duration(milliseconds: 220),
            curve: Curves.easeOutCubic,
            alignment: Alignment.bottomCenter,
            child: activeLining
                ? Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _CollapsedLiningHeader(
                        viewModel: widget.viewModel,
                        isExpanded: _isExpanded,
                        onOpenSection: _openSection,
                        onToggleExpand: () =>
                            setState(() => _isExpanded = !_isExpanded),
                      ),
                      if (!_isExpanded &&
                          widget.viewModel.pendingAttachments.isNotEmpty)
                        _CollapsedAttachmentsStrip(
                          attachments: widget.viewModel.pendingAttachments,
                          onRemove: widget.viewModel.removePendingAttachment,
                          onTapChip: () =>
                              _openSection(SignalSection.attachments),
                        ),
                      if (_isExpanded)
                        SizedBox(
                          height: expandedHeight,
                          child: _ExpandedLiningWorkspace(
                            viewModel: widget.viewModel,
                            selectedSection: _selectedSection,
                            onSelectSection: (s) =>
                                setState(() => _selectedSection = s),
                            onPickAttachment: widget.onPickAttachment,
                          ),
                        ),
                      const SizedBox(height: 4),
                    ],
                  )
                : const SizedBox.shrink(),
          ),
          widget.innerComposer,
        ],
      ),
    );
  }
}

class _CollapsedLiningHeader extends StatelessWidget {
  const _CollapsedLiningHeader({
    required this.viewModel,
    required this.isExpanded,
    required this.onOpenSection,
    required this.onToggleExpand,
  });

  final ChatViewModel viewModel;
  final bool isExpanded;
  final ValueChanged<SignalSection> onOpenSection;
  final VoidCallback onToggleExpand;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final cfg = viewModel.instantConfig;
    final langCode = Localizations.localeOf(context).languageCode.toUpperCase();
    final now = TimeOfDay.now();
    final timeStr =
        '${now.hour.toString().padLeft(2, '0')}:${now.minute.toString().padLeft(2, '0')}';

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
      child: Row(
        children: [
          Expanded(
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  if (cfg.shareDateTime)
                    _MiniSignalSummaryBadge(
                      icon: Icons.schedule_rounded,
                      label: timeStr,
                      onTap: () => onOpenSection(SignalSection.dateTime),
                    ),
                  if (cfg.shareLocale)
                    _MiniSignalSummaryBadge(
                      icon: Icons.translate_rounded,
                      label: langCode,
                      onTap: () => onOpenSection(SignalSection.locale),
                    ),
                  if (cfg.shareDevice)
                    _MiniSignalSummaryBadge(
                      icon: Icons.devices_rounded,
                      label: InstantContextConfig.currentOsLabel(),
                      onTap: () => onOpenSection(SignalSection.device),
                    ),
                  if (cfg.shareLocation)
                    _MiniSignalSummaryBadge(
                      icon: Icons.location_on_outlined,
                      label: cfg.displayLabel.isNotEmpty
                          ? cfg.displayLabel
                          : l10n.signalsLocationTitle,
                      onTap: () => onOpenSection(SignalSection.location),
                    ),
                  if (cfg.shareWeather)
                    _MiniSignalSummaryBadge(
                      icon: Icons.wb_sunny_outlined,
                      label: l10n.signalsWeatherTitle,
                      onTap: () => onOpenSection(SignalSection.weather),
                    ),
                  if (cfg.shareClipboard)
                    _MiniSignalSummaryBadge(
                      icon: Icons.content_paste_rounded,
                      label: l10n.signalsClipboardTitle,
                      onTap: () => onOpenSection(SignalSection.clipboard),
                    ),
                ],
              ),
            ),
          ),
          const SizedBox(width: 6),
          Tooltip(
            message: isExpanded
                ? l10n.signalsCollapseTooltip
                : l10n.signalsExpandTooltip,
            child: InkWell(
              borderRadius: BorderRadius.circular(8),
              onTap: onToggleExpand,
              child: Padding(
                padding: const EdgeInsets.all(4),
                child: Icon(
                  isExpanded
                      ? Icons.keyboard_arrow_down_rounded
                      : Icons.keyboard_arrow_up_rounded,
                  size: 19,
                  color: spec.subtextColor,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _MiniSignalSummaryBadge extends StatelessWidget {
  const _MiniSignalSummaryBadge({
    required this.icon,
    required this.label,
    required this.onTap,
  });

  final IconData icon;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    return Padding(
      padding: const EdgeInsets.only(right: 6),
      child: InkWell(
        borderRadius: BorderRadius.circular(999),
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
          decoration: BoxDecoration(
            color: spec.surfaceColor.withValues(alpha: 0.72),
            borderRadius: BorderRadius.circular(999),
            border: Border.all(color: spec.borderColor.withValues(alpha: 0.7)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon, size: 12, color: spec.accentColor),
              const SizedBox(width: 4),
              Text(
                label,
                style: TextStyle(
                  color: spec.subtextColor,
                  fontSize: 11,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _CollapsedAttachmentsStrip extends StatelessWidget {
  const _CollapsedAttachmentsStrip({
    required this.attachments,
    required this.onRemove,
    required this.onTapChip,
  });

  final List<AttachmentRef> attachments;
  final void Function(String id) onRemove;
  final VoidCallback onTapChip;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(10, 4, 10, 2),
      child: Wrap(
        spacing: 8,
        runSpacing: 6,
        children: attachments.map((att) {
          return ActionChip(
            visualDensity: VisualDensity.compact,
            backgroundColor: spec.surfaceColor.withValues(alpha: 0.9),
            side: BorderSide(color: spec.accentColor.withValues(alpha: 0.45)),
            avatar: Icon(
              att.isImage
                  ? Icons.image_outlined
                  : Icons.insert_drive_file_outlined,
              size: 14,
              color: spec.accentColor,
            ),
            label: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  att.filename,
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(width: 6),
                InkWell(
                  onTap: () => onRemove(att.id),
                  child: Icon(
                    Icons.close_rounded,
                    size: 13.5,
                    color: spec.subtextColor,
                  ),
                ),
              ],
            ),
            onPressed: onTapChip,
          );
        }).toList(),
      ),
    );
  }
}

class _ExpandedLiningWorkspace extends StatelessWidget {
  const _ExpandedLiningWorkspace({
    required this.viewModel,
    required this.selectedSection,
    required this.onSelectSection,
    this.onPickAttachment,
  });

  final ChatViewModel viewModel;
  final SignalSection selectedSection;
  final ValueChanged<SignalSection> onSelectSection;
  final VoidCallback? onPickAttachment;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;

    return Container(
      margin: const EdgeInsets.fromLTRB(6, 4, 6, 2),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: spec.surfaceColor.withValues(alpha: 0.62),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: spec.borderColor.withValues(alpha: 0.7)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Left sidebar: selectable Repères rows + independent ON/OFF toggle
          SizedBox(
            width: 212,
            child: _SignalsSidebarNav(
              viewModel: viewModel,
              selectedSection: selectedSection,
              onSelectSection: onSelectSection,
            ),
          ),
          const SizedBox(width: 10),
          VerticalDivider(
            width: 1,
            thickness: 1,
            color: spec.borderColor.withValues(alpha: 0.7),
          ),
          const SizedBox(width: 10),

          // Right interactive visualization panel
          Expanded(
            child: SignalsDetailWorkspace(
              section: selectedSection,
              viewModel: viewModel,
              onSelectSection: onSelectSection,
              onPickAttachment: onPickAttachment,
            ),
          ),
        ],
      ),
    );
  }
}

class _SignalsSidebarNav extends StatelessWidget {
  const _SignalsSidebarNav({
    required this.viewModel,
    required this.selectedSection,
    required this.onSelectSection,
  });

  final ChatViewModel viewModel;
  final SignalSection selectedSection;
  final ValueChanged<SignalSection> onSelectSection;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final cfg = viewModel.instantConfig;
    final attCount = viewModel.pendingAttachments.length;

    return ListView(
      padding: EdgeInsets.zero,
      children: [
        _SidebarNavItem(
          icon: Icons.schedule_rounded,
          label: l10n.signalsDateTimeTitle,
          isSelected: selectedSection == SignalSection.dateTime,
          isEnabled: cfg.shareDateTime,
          onSelect: () => onSelectSection(SignalSection.dateTime),
          onToggleEnabled: () => viewModel.updateInstantConfig(
            cfg.copyWith(shareDateTime: !cfg.shareDateTime),
          ),
        ),
        const SizedBox(height: 5),
        _SidebarNavItem(
          icon: Icons.translate_rounded,
          label: l10n.signalsLocaleTitle,
          isSelected: selectedSection == SignalSection.locale,
          isEnabled: cfg.shareLocale,
          onSelect: () => onSelectSection(SignalSection.locale),
          onToggleEnabled: () => viewModel.updateInstantConfig(
            cfg.copyWith(shareLocale: !cfg.shareLocale),
          ),
        ),
        const SizedBox(height: 5),
        _SidebarNavItem(
          icon: Icons.devices_rounded,
          label: l10n.signalsDeviceTitle,
          trailingHint: InstantContextConfig.currentOsLabel(),
          isSelected: selectedSection == SignalSection.device,
          isEnabled: cfg.shareDevice,
          onSelect: () => onSelectSection(SignalSection.device),
          onToggleEnabled: () => viewModel.updateInstantConfig(
            cfg.copyWith(shareDevice: !cfg.shareDevice),
          ),
        ),
        const SizedBox(height: 5),
        _SidebarNavItem(
          icon: Icons.location_on_outlined,
          label: l10n.signalsLocationTitle,
          trailingHint: cfg.displayLabel.isNotEmpty ? cfg.displayLabel : null,
          isSelected: selectedSection == SignalSection.location,
          isEnabled: cfg.shareLocation,
          onSelect: () => onSelectSection(SignalSection.location),
          onToggleEnabled: () {
            final nextLoc = !cfg.shareLocation;
            viewModel.updateInstantConfig(
              cfg.copyWith(
                shareLocation: nextLoc,
                shareWeather: nextLoc ? cfg.shareWeather : false,
              ),
            );
          },
        ),
        const SizedBox(height: 5),
        _SidebarNavItem(
          icon: Icons.wb_sunny_outlined,
          label: l10n.signalsWeatherTitle,
          isSelected: selectedSection == SignalSection.weather,
          isEnabled: cfg.shareWeather,
          onSelect: () => onSelectSection(SignalSection.weather),
          onToggleEnabled: () {
            final nextWeather = !cfg.shareWeather;
            viewModel.updateInstantConfig(
              cfg.copyWith(
                shareWeather: nextWeather,
                shareLocation: nextWeather ? true : cfg.shareLocation,
              ),
            );
          },
        ),
        const SizedBox(height: 5),
        _SidebarNavItem(
          icon: Icons.content_paste_rounded,
          label: l10n.signalsClipboardTitle,
          isSelected: selectedSection == SignalSection.clipboard,
          isEnabled: cfg.shareClipboard,
          onSelect: () => onSelectSection(SignalSection.clipboard),
          onToggleEnabled: () => viewModel.updateInstantConfig(
            cfg.copyWith(shareClipboard: !cfg.shareClipboard),
          ),
        ),
        const SizedBox(height: 5),
        _SidebarNavItem(
          icon: Icons.collections_outlined,
          label: attCount > 0
              ? '${l10n.signalsAttachmentsLabel} ($attCount)'
              : l10n.signalsAttachmentsLabel,
          isSelected: selectedSection == SignalSection.attachments,
          isEnabled: attCount > 0,
          showToggle: false,
          onSelect: () => onSelectSection(SignalSection.attachments),
        ),
      ],
    );
  }
}

class _SidebarNavItem extends StatelessWidget {
  const _SidebarNavItem({
    required this.icon,
    required this.label,
    required this.isSelected,
    required this.isEnabled,
    required this.onSelect,
    this.onToggleEnabled,
    this.trailingHint,
    this.showToggle = true,
  });

  final IconData icon;
  final String label;
  final bool isSelected;
  final bool isEnabled;
  final VoidCallback onSelect;
  final VoidCallback? onToggleEnabled;
  final String? trailingHint;
  final bool showToggle;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;

    return Material(
      color: isSelected
          ? spec.accentColor.withValues(alpha: 0.16)
          : spec.backgroundColor.withValues(alpha: 0.45),
      borderRadius: BorderRadius.circular(10),
      child: InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: onSelect,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7.5),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: isSelected
                  ? spec.accentColor
                  : (isEnabled
                      ? spec.accentColor.withValues(alpha: 0.4)
                      : spec.borderColor),
              width: isSelected ? 1.4 : 1.0,
            ),
          ),
          child: Row(
            children: [
              Icon(
                icon,
                size: 15.5,
                color: (isEnabled || isSelected)
                    ? spec.accentColor
                    : spec.subtextColor,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: (isEnabled || isSelected)
                        ? spec.textColor
                        : spec.subtextColor,
                    fontSize: 12,
                    fontWeight: isSelected ? FontWeight.w700 : FontWeight.w600,
                  ),
                ),
              ),
              if (trailingHint != null && trailingHint!.isNotEmpty) ...[
                ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 56),
                  child: Text(
                    trailingHint!,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: spec.subtextColor,
                      fontSize: 10.5,
                    ),
                  ),
                ),
                const SizedBox(width: 4),
              ],
              if (showToggle && onToggleEnabled != null)
                InkWell(
                  borderRadius: BorderRadius.circular(999),
                  onTap: onToggleEnabled,
                  child: Padding(
                    padding: const EdgeInsets.all(2),
                    child: Icon(
                      isEnabled
                          ? Icons.check_circle_rounded
                          : Icons.radio_button_unchecked_rounded,
                      size: 15,
                      color: isEnabled ? spec.accentColor : spec.subtextColor,
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
