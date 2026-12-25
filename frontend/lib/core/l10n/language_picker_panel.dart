import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../../design_system/design_system.dart';
import 'locale_controller.dart';

/// Scalable language selector engineered for 80+ community languages:
/// - Instant live search across native name, English name, and ISO code
/// - Live GitHub catalog sync (`assets/l10n/index.json`) with offline fallback
/// - Shows Built-in (EN), Cached, or Cloud-downloadable state with inline progress.
class LanguagePickerPanel extends StatefulWidget {
  const LanguagePickerPanel({
    super.key,
    required this.localeController,
    this.onSelected,
    this.onClose,
    this.maxListHeight = 340,
  });

  final LocaleController localeController;
  final VoidCallback? onSelected;
  final VoidCallback? onClose;
  final double maxListHeight;

  @override
  State<LanguagePickerPanel> createState() => _LanguagePickerPanelState();
}

class _LanguagePickerPanelState extends State<LanguagePickerPanel> {
  final TextEditingController _searchCtrl = TextEditingController();
  String _query = '';

  @override
  void initState() {
    super.initState();
    if (!widget.localeController.hasSyncedCatalogOnce) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && !widget.localeController.hasSyncedCatalogOnce) {
          unawaited(widget.localeController.refreshAvailableLanguages());
        }
      });
    }
  }

  @override
  void dispose() {
    _searchCtrl.dispose();
    super.dispose();
  }

  List<LanguagePackInfo> _filtered(List<LanguagePackInfo> all) {
    final q = _query.trim().toLowerCase();
    if (q.isEmpty) return all;
    return all.where((lang) {
      return lang.code.toLowerCase().contains(q) ||
          lang.shortCode.toLowerCase().contains(q) ||
          lang.nativeName.toLowerCase().contains(q) ||
          lang.englishName.toLowerCase().contains(q);
    }).toList();
  }

  Future<void> _pick(LanguagePackInfo lang) async {
    final ok = await widget.localeController.setLocaleByCode(lang.code);
    if (ok && mounted) {
      widget.onSelected?.call();
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    return ListenableBuilder(
      listenable: widget.localeController,
      builder: (_, _) {
        final all = widget.localeController.availableLanguages;
        final filtered = _filtered(all);
        final activeCode = widget.localeController.activeCode;
        final downloading = widget.localeController.downloadingCode;
        final refreshing = widget.localeController.isRefreshingCatalog;
        final error = widget.localeController.lastError;

        final opaqueFill = Color.alphaBlend(
          spec.surfaceColor.withValues(alpha: 0.96),
          spec.backgroundColor,
        );

        return Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: opaqueFill,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(
              color: spec.accentColor.withValues(alpha: 0.42),
            ),
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: 0.32),
                blurRadius: 24,
                offset: const Offset(0, 10),
              ),
            ],
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Icon(
                    Icons.translate_rounded,
                    size: 16,
                    color: spec.accentColor,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Languages (${all.length})',
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 13.5,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                  if (refreshing)
                    const Padding(
                      padding: EdgeInsets.symmetric(horizontal: 6),
                      child: DsLoader(size: 15),
                    )
                  else
                    DsIconButton(
                      icon: Icons.cloud_sync_outlined,
                      size: 16,
                      tooltip: 'Sync languages from GitHub',
                      onPressed: widget.localeController.refreshAvailableLanguages,
                    ),
                  if (widget.onClose != null)
                    DsIconButton(
                      icon: Icons.close_rounded,
                      size: 16,
                      onPressed: widget.onClose,
                    ),
                ],
              ),
              const SizedBox(height: 8),
              DsTextField(
                controller: _searchCtrl,
                hint: 'Search language (e.g. Français, Español, ja)...',
                prefixIcon: Icons.search_rounded,
                onChanged: (v) => setState(() => _query = v),
              ),
              if (error != null) ...[
                const SizedBox(height: 6),
                Text(
                  error,
                  style: TextStyle(
                    color: spec.subtextColor,
                    fontSize: 11.5,
                  ),
                ),
              ],
              const SizedBox(height: 8),
              ConstrainedBox(
                constraints: BoxConstraints(maxHeight: widget.maxListHeight),
                child: filtered.isEmpty
                    ? Padding(
                        padding: const EdgeInsets.symmetric(vertical: 20),
                        child: Text(
                          'No matching language.',
                          textAlign: TextAlign.center,
                          style: TextStyle(
                            color: spec.subtextColor,
                            fontSize: 12.5,
                          ),
                        ),
                      )
                    : ListView.separated(
                        shrinkWrap: true,
                        itemCount: filtered.length,
                        separatorBuilder: (_, _) => const SizedBox(height: 4),
                        itemBuilder: (_, idx) {
                          final lang = filtered[idx];
                          final isActive = lang.code == activeCode;
                          final isBusy = downloading == lang.code;
                          final cached =
                              widget.localeController.isPackCached(lang.code);

                          return _LanguageRowTile(
                            lang: lang,
                            active: isActive,
                            downloading: isBusy,
                            cached: cached,
                            onTap: isBusy ? null : () => _pick(lang),
                          );
                        },
                      ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _LanguageRowTile extends StatefulWidget {
  const _LanguageRowTile({
    required this.lang,
    required this.active,
    required this.downloading,
    required this.cached,
    required this.onTap,
  });

  final LanguagePackInfo lang;
  final bool active;
  final bool downloading;
  final bool cached;
  final VoidCallback? onTap;

  @override
  State<_LanguageRowTile> createState() => _LanguageRowTileState();
}

class _LanguageRowTileState extends State<_LanguageRowTile> {
  bool _hovered = false;

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final bg = widget.active
        ? spec.accentColor.withValues(alpha: 0.16)
        : (_hovered
            ? spec.headerColor.withValues(alpha: 0.85)
            : Colors.transparent);

    return MouseRegion(
      cursor: widget.onTap == null
          ? SystemMouseCursors.basic
          : SystemMouseCursors.click,
      onEnter: (_) => setState(() => _hovered = true),
      onExit: (_) => setState(() => _hovered = false),
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: widget.onTap,
        child: AnimatedContainer(
          duration: DsMotion.micro,
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
          decoration: BoxDecoration(
            color: bg,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: widget.active
                  ? spec.accentColor.withValues(alpha: 0.45)
                  : Colors.transparent,
            ),
          ),
          child: Row(
            children: [
              Container(
                width: 34,
                height: 24,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: spec.headerColor,
                  borderRadius: BorderRadius.circular(7),
                  border: Border.all(color: spec.borderColor),
                ),
                child: Text(
                  widget.lang.shortCode,
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 10.5,
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      widget.lang.nativeName,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 13,
                        fontWeight:
                            widget.active ? FontWeight.w800 : FontWeight.w600,
                      ),
                    ),
                    if (widget.lang.englishName.toLowerCase() !=
                        widget.lang.nativeName.toLowerCase())
                      Text(
                        widget.lang.englishName,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          color: spec.subtextColor,
                          fontSize: 11,
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              if (widget.downloading)
                const DsLoader(size: 15)
              else if (widget.active)
                Icon(
                  Icons.check_rounded,
                  size: 16,
                  color: spec.accentColor,
                )
              else if (widget.lang.isEmbedded)
                _StatusBadge(label: 'Built-in', color: spec.subtextColor)
              else if (widget.cached)
                _StatusBadge(label: 'Local', color: spec.accentColor)
              else
                Icon(
                  Icons.cloud_download_outlined,
                  size: 15,
                  color: spec.subtextColor,
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _StatusBadge extends StatelessWidget {
  const _StatusBadge({required this.label, required this.color});

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Text(
        label,
        style: TextStyle(
          color: color,
          fontSize: 10,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}
