import 'package:material_ui/material_ui.dart';

import '../../../core/l10n/locale_controller.dart';
import '../../../design_system/design_system.dart';
import '../controllers/chat_controller.dart';
import '../models/chat_models.dart';
import '../models/model_preferences.dart';
import 'provider_logo_badge.dart';

/// Clean 2-page drill-down Chat Model Selector:
/// - **Page 0 (Home)**: User's ordered preferred models for `text-generation` from
///   `model.yaml` (with ⚠️ for deprecated and ⛔ for removed models — never deleted),
///   followed below by clean Provider rows (provider brand logo on the left, `>`
///   chevron on the far right).
/// - **Page 1 (Provider Detail)**: Clicking a provider smoothly replaces the entire
///   tray with a spacious, dedicated view of that provider's full model list + search
///   + 1-click favorite starring, with a `←` back button to return to Page 0.
class ChatModelPickerTray extends StatefulWidget {
  const ChatModelPickerTray({
    super.key,
    required this.controller,
    required this.onSelect,
    this.isOpen = true,
    this.onOpenModelSettings,
  });

  final ChatController controller;
  final ValueChanged<String> onSelect;
  final bool isOpen;
  final VoidCallback? onOpenModelSettings;

  @override
  State<ChatModelPickerTray> createState() => _ChatModelPickerTrayState();
}

class _ChatModelPickerTrayState extends State<ChatModelPickerTray> {
  String? _activeProviderId;
  String _providerQuery = '';
  bool _refreshing = false;

  @override
  void didUpdateWidget(covariant ChatModelPickerTray oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.isOpen && !widget.isOpen && _activeProviderId != null) {
      _activeProviderId = null;
      _providerQuery = '';
    }
  }

  Future<void> _handleRefresh() async {
    if (_refreshing) return;
    setState(() => _refreshing = true);
    try {
      await widget.controller.refreshModels(forceRefresh: true);
    } finally {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  Map<String, List<ChatModelOption>> _groupByProvider(
    List<ChatModelOption> models,
  ) {
    final grouped = <String, List<ChatModelOption>>{};
    for (final m in models) {
      grouped.putIfAbsent(m.provider, () => <ChatModelOption>[]).add(m);
    }
    return grouped;
  }

  String _formatPrice(ChatModelOption m) {
    if (m.inputPricePer1m != null &&
        m.outputPricePer1m != null &&
        (m.inputPricePer1m! > 0 || m.outputPricePer1m! > 0)) {
      return '\$${m.inputPricePer1m!.toStringAsFixed(2)} / \$${m.outputPricePer1m!.toStringAsFixed(2)}';
    }
    return '';
  }

  @override
  Widget build(BuildContext context) {
    final byProvider = _groupByProvider(widget.controller.models);
    final activeId =
        _activeProviderId != null && byProvider.containsKey(_activeProviderId)
            ? _activeProviderId
            : null;

    return AnimatedSwitcher(
      duration: DsMotion.micro,
      switchInCurve: DsMotion.organic,
      switchOutCurve: DsMotion.organic,
      layoutBuilder: (currentChild, previousChildren) => Stack(
        alignment: Alignment.topCenter,
        children: [
          ...previousChildren,
          ?currentChild,
        ],
      ),
      transitionBuilder: (child, animation) {
        final isProviderPage = child.key != const ValueKey('home');
        final startDx = isProviderPage ? 18.0 : -18.0;
        // Use Transform.translate (never SlideTransition / RenderFractionalTranslation)
        // so pointer hit-testing during layout animations never asserts on !debugNeedsLayout.
        return FadeTransition(
          opacity: animation,
          child: AnimatedBuilder(
            animation: animation,
            builder: (_, c) => Transform.translate(
              offset: Offset(startDx * (1.0 - animation.value), 0.0),
              child: c,
            ),
            child: child,
          ),
        );
      },
      child: activeId == null
          ? _buildHomePage(context, byProvider)
          : _buildProviderPage(context, activeId, byProvider[activeId]!),
    );
  }

  Widget _buildHomePage(
    BuildContext context,
    Map<String, List<ChatModelOption>> byProvider,
  ) {
    final spec = context.ds;
    final l10n = context.l10n;
    final chat = widget.controller;
    final preferred = chat.preferredChatModels;
    final selectedId = chat.selectedModel?.id;

    return ConstrainedBox(
      key: const ValueKey('home'),
      constraints: const BoxConstraints(maxHeight: 380),
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(8, 6, 8, 8),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            // Header: Preferred models + Settings shortcut + Refresh
            Row(
              children: [
                Icon(Icons.star_rounded, size: 14, color: spec.accentColor),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    l10n.modelsPreferredSection,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: spec.subtextColor,
                      fontSize: 11.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                if (widget.onOpenModelSettings != null)
                  DsIconButton(
                    icon: Icons.tune_rounded,
                    size: 14,
                    tooltip: l10n.modelsManageYamlTooltip,
                    onPressed: widget.onOpenModelSettings,
                  ),
                if (_refreshing)
                  const Padding(
                    padding: EdgeInsets.all(6),
                    child: DsLoader(size: 14),
                  )
                else
                  DsIconButton(
                    icon: Icons.refresh_rounded,
                    size: 14,
                    tooltip: l10n.chatRefreshModelsTooltip,
                    onPressed: _handleRefresh,
                  ),
              ],
            ),

            if (preferred.isEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(4, 2, 4, 8),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        l10n.modelsPreferredEmptyHint,
                        style: TextStyle(
                          color: spec.subtextColor,
                          fontSize: 11.5,
                        ),
                      ),
                    ),
                    if (widget.onOpenModelSettings != null)
                      DsButton(
                        label: l10n.modelsConfigureButton,
                        compact: true,
                        onPressed: widget.onOpenModelSettings,
                      ),
                  ],
                ),
              )
            else
              Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  for (final item in preferred)
                    _PreferredModelRow(
                      item: item,
                      active:
                          item.liveModel != null &&
                          item.liveModel!.id == selectedId,
                      apiClient: chat.session.api,
                      priceLabel: item.liveModel != null
                          ? _formatPrice(item.liveModel!)
                          : '',
                      deprecatedLabel:
                          item.liveModel?.deprecationNote ??
                          l10n.modelsStatusDeprecated,
                      removedLabel: l10n.modelsStatusRemoved,
                      onSelect: item.isSelectable && item.liveModel != null
                          ? () => widget.onSelect(item.liveModel!.id)
                          : null,
                    ),
                ],
              ),

            if (byProvider.isNotEmpty) ...[
              Container(
                margin: const EdgeInsets.symmetric(vertical: 8),
                height: 1,
                color: spec.borderColor.withValues(alpha: 0.55),
              ),
              Padding(
                padding: const EdgeInsets.fromLTRB(2, 0, 2, 4),
                child: Text(
                  l10n.modelsProvidersSection,
                  style: TextStyle(
                    color: spec.subtextColor,
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              for (final entry in byProvider.entries)
                _ProviderNavRow(
                  providerId: entry.key,
                  providerLogoSlug: entry.value.first.effectiveLogoSlug,
                  providerLabel: entry.value.first.effectiveProviderLabel,
                  modelCount: entry.value.length,
                  apiClient: chat.session.api,
                  onTap: () => setState(() {
                    _activeProviderId = entry.key;
                    _providerQuery = '';
                  }),
                ),
            ] else if (preferred.isEmpty)
              Padding(
                padding: const EdgeInsets.all(10),
                child: Text(
                  l10n.chatNoModels,
                  style: TextStyle(color: spec.subtextColor, fontSize: 12.5),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildProviderPage(
    BuildContext context,
    String providerId,
    List<ChatModelOption> models,
  ) {
    final spec = context.ds;
    final l10n = context.l10n;
    final chat = widget.controller;
    final prefs = chat.modelPreferences;
    final selectedId = chat.selectedModel?.id;
    final first = models.first;

    final q = _providerQuery.trim().toLowerCase();
    final visibleModels = q.isEmpty
        ? models
        : models
              .where(
                (m) =>
                    m.displayName.toLowerCase().contains(q) ||
                    m.id.toLowerCase().contains(q),
              )
              .toList();

    return ConstrainedBox(
      key: ValueKey('provider:$providerId'),
      constraints: const BoxConstraints(maxHeight: 420),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(8, 6, 8, 8),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            // Dedicated Provider Page Header: Back + Provider Logo + Name + Count + Refresh
            Row(
              children: [
                DsIconButton(
                  icon: Icons.arrow_back_rounded,
                  size: 16,
                  tooltip: l10n.backToHome,
                  onPressed: () => setState(() {
                    _activeProviderId = null;
                    _providerQuery = '';
                  }),
                ),
                const SizedBox(width: 4),
                ProviderLogoBadge(
                  providerId: first.effectiveLogoSlug,
                  apiClient: chat.session.api,
                  size: 18,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    first.effectiveProviderLabel,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      color: spec.textColor,
                      fontSize: 13.5,
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                ),
                Text(
                  '${visibleModels.length}',
                  style: spec.tabular(
                    TextStyle(color: spec.subtextColor, fontSize: 11.5),
                  ),
                ),
                const SizedBox(width: 4),
                if (_refreshing)
                  const Padding(
                    padding: EdgeInsets.all(6),
                    child: DsLoader(size: 14),
                  )
                else
                  DsIconButton(
                    icon: Icons.refresh_rounded,
                    size: 14,
                    tooltip: l10n.chatRefreshModelsTooltip,
                    onPressed: _handleRefresh,
                  ),
              ],
            ),

            if (models.length > 5) ...[
              const SizedBox(height: 6),
              DsTextField(
                hint: l10n.chatFilterModelsHint,
                prefixIcon: Icons.search_rounded,
                onChanged: (v) => setState(() => _providerQuery = v),
              ),
            ],
            const SizedBox(height: 6),

            // Full spacious scrollable model list for this provider
            Flexible(
              child: ListView.builder(
                shrinkWrap: true,
                itemCount: visibleModels.length,
                itemBuilder: (_, i) {
                  final m = visibleModels[i];
                  final active = m.id == selectedId;
                  final fav = prefs?.isFavorite('text-generation', m.id) ?? false;
                  final price = _formatPrice(m);
                  return GestureDetector(
                    onTap: () => widget.onSelect(m.id),
                    child: MouseRegion(
                      cursor: SystemMouseCursors.click,
                      child: Container(
                        margin: const EdgeInsets.symmetric(vertical: 2),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 7,
                        ),
                        decoration: BoxDecoration(
                          color: active
                              ? spec.accentColor.withValues(alpha: 0.14)
                              : Colors.transparent,
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(
                            color: active
                                ? spec.accentColor.withValues(alpha: 0.45)
                                : Colors.transparent,
                          ),
                        ),
                        child: Row(
                          children: [
                            if (m.isDeprecated)
                              Tooltip(
                                message:
                                    m.deprecationNote ??
                                    l10n.modelsStatusDeprecated,
                                child: Icon(
                                  Icons.warning_amber_rounded,
                                  size: 16,
                                  color: spec.warningColor,
                                ),
                              )
                            else
                              ProviderLogoBadge(
                                providerId: m.modelLogoSlug,
                                apiClient: chat.session.api,
                                size: 16,
                              ),
                            const SizedBox(width: 9),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    m.displayName,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      color: spec.textColor,
                                      fontSize: 12.5,
                                      fontWeight: active
                                          ? FontWeight.w700
                                          : FontWeight.w500,
                                    ),
                                  ),
                                  if (m.hasDistinctDescription)
                                    Text(
                                      m.description!,
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: TextStyle(
                                        color: spec.subtextColor,
                                        fontSize: 10.5,
                                      ),
                                    ),
                                ],
                              ),
                            ),
                            if (price.isNotEmpty) ...[
                              const SizedBox(width: 8),
                              Text(
                                price,
                                style: spec.tabular(
                                  TextStyle(
                                    color: spec.subtextColor,
                                    fontSize: 11,
                                  ),
                                ),
                              ),
                            ],
                            if (prefs != null) ...[
                              const SizedBox(width: 4),
                              Tooltip(
                                message: l10n.modelsPinFavoriteTooltip,
                                child: GestureDetector(
                                  onTap: () => prefs.toggleModel(
                                    'text-generation',
                                    m.id,
                                  ),
                                  child: Padding(
                                    padding: const EdgeInsets.all(4),
                                    child: Icon(
                                      fav
                                          ? Icons.star_rounded
                                          : Icons.star_outline_rounded,
                                      size: 15,
                                      color: fav
                                          ? spec.accentColor
                                          : spec.subtextColor,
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
                },
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _PreferredModelRow extends StatelessWidget {
  const _PreferredModelRow({
    required this.item,
    required this.active,
    required this.apiClient,
    required this.priceLabel,
    required this.deprecatedLabel,
    required this.removedLabel,
    required this.onSelect,
  });

  final ResolvedPreferredModel item;
  final bool active;
  final dynamic apiClient;
  final String priceLabel;
  final String deprecatedLabel;
  final String removedLabel;
  final VoidCallback? onSelect;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final removed = item.state == ModelAvailabilityState.removed;
    final deprecated = item.state == ModelAvailabilityState.deprecated;

    final Widget leading;
    if (removed) {
      leading = Tooltip(
        message: removedLabel,
        child: Icon(Icons.block_rounded, size: 16, color: spec.dangerColor),
      );
    } else if (deprecated) {
      leading = Tooltip(
        message: deprecatedLabel,
        child: Icon(
          Icons.warning_amber_rounded,
          size: 16,
          color: spec.warningColor,
        ),
      );
    } else {
      leading = ProviderLogoBadge(
        providerId: item.liveModel!.modelLogoSlug,
        apiClient: apiClient,
        size: 16,
      );
    }

    return Opacity(
      opacity: removed ? 0.58 : 1.0,
      child: GestureDetector(
        onTap: onSelect,
        child: MouseRegion(
          cursor: onSelect != null
              ? SystemMouseCursors.click
              : SystemMouseCursors.forbidden,
          child: Container(
            margin: const EdgeInsets.symmetric(vertical: 2),
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
            decoration: BoxDecoration(
              color: active
                  ? spec.accentColor.withValues(alpha: 0.14)
                  : Colors.transparent,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(
                color: active
                    ? spec.accentColor.withValues(alpha: 0.45)
                    : (removed
                          ? spec.dangerColor.withValues(alpha: 0.25)
                          : (deprecated
                                ? spec.warningColor.withValues(alpha: 0.30)
                                : Colors.transparent)),
              ),
            ),
            child: Row(
              children: [
                leading,
                const SizedBox(width: 9),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        item.displayName,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          color: spec.textColor,
                          fontSize: 12.5,
                          fontWeight: active
                              ? FontWeight.w700
                              : FontWeight.w500,
                          decoration: removed
                              ? TextDecoration.lineThrough
                              : TextDecoration.none,
                        ),
                      ),
                      if (removed || deprecated)
                        Text(
                          removed ? removedLabel : deprecatedLabel,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: removed
                                ? spec.dangerColor
                                : spec.warningColor,
                            fontSize: 10.5,
                          ),
                        ),
                    ],
                  ),
                ),
                if (priceLabel.isNotEmpty) ...[
                  const SizedBox(width: 8),
                  Text(
                    priceLabel,
                    style: spec.tabular(
                      TextStyle(color: spec.subtextColor, fontSize: 11),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _ProviderNavRow extends StatelessWidget {
  const _ProviderNavRow({
    required this.providerId,
    required this.providerLogoSlug,
    required this.providerLabel,
    required this.modelCount,
    required this.apiClient,
    required this.onTap,
  });

  final String providerId;
  final String providerLogoSlug;
  final String providerLabel;
  final int modelCount;
  final dynamic apiClient;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return GestureDetector(
      onTap: onTap,
      child: MouseRegion(
        cursor: SystemMouseCursors.click,
        child: Container(
          margin: const EdgeInsets.symmetric(vertical: 2),
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
          decoration: BoxDecoration(
            color: spec.surfaceColor.withValues(alpha: 0.45),
            borderRadius: BorderRadius.circular(11),
            border: Border.all(color: spec.borderColor.withValues(alpha: 0.65)),
          ),
          child: Row(
            children: [
              ProviderLogoBadge(
                providerId: providerLogoSlug,
                apiClient: apiClient,
                size: 18,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  providerLabel,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              Text(
                '$modelCount',
                style: spec.tabular(
                  TextStyle(color: spec.subtextColor, fontSize: 11.5),
                ),
              ),
              const SizedBox(width: 6),
              Icon(
                Icons.chevron_right_rounded,
                size: 18,
                color: spec.subtextColor,
              ),
            ],
          ),
        ),
      ),
    );
  }
}
