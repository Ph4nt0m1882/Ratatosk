import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';

import '../primitives/ds_surface.dart';
import '../secrets/easter_egg_registry.dart';
import '../theme/app_theme_spec.dart';

/// Credit entry displayed in the transparent Open Source About page (Rules 1.3 & 3.4).
class DsCreditEntry {
  const DsCreditEntry({
    required this.name,
    required this.role,
    required this.license,
  });

  final String name;
  final String role;
  final String license;
}

/// Reusable transparent "About, Tech Specs & Open Source Credits" view.
/// This is intentionally the ONLY place where the underlying Flutter framework is named.
class DsAboutPanel extends StatefulWidget {
  const DsAboutPanel({
    super.key,
    required this.appName,
    required this.version,
    required this.tagline,
    required this.specs,
    required this.credits,
    this.logo,
    this.easterEggs,
    this.onSpecSecretTapped,
    this.specsHeading = 'Technical specifications',
    this.creditsHeading = 'Open Source credits & acknowledgements',
    this.secretsLabel = 'Hidden details discovered',
  });

  final String appName;
  final String version;
  final String tagline;
  final Map<String, String> specs;
  final List<DsCreditEntry> credits;
  final Widget? logo;
  final EasterEggRegistry? easterEggs;
  final VoidCallback? onSpecSecretTapped;
  final String specsHeading;
  final String creditsHeading;
  final String secretsLabel;

  @override
  State<DsAboutPanel> createState() => _DsAboutPanelState();
}

class _DsAboutPanelState extends State<DsAboutPanel> {
  int _versionTaps = 0;

  void _handleVersionTap() {
    _versionTaps++;
    if (_versionTaps >= 5) {
      _versionTaps = 0;
      widget.onSpecSecretTapped?.call();
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final platformName = kIsWeb ? 'Web' : defaultTargetPlatform.name;

    return SingleChildScrollView(
      padding: const EdgeInsets.all(20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          DsSurface(
            useHeaderFill: true,
            elevated: false,
            radius: 18,
            child: Row(
              children: [
                if (widget.logo != null) ...[
                  widget.logo!,
                  const SizedBox(width: 14),
                ],
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        widget.appName,
                        style: TextStyle(
                          color: spec.textColor,
                          fontSize: 19,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        widget.tagline,
                        style: TextStyle(color: spec.subtextColor, fontSize: 13),
                      ),
                    ],
                  ),
                ),
                GestureDetector(
                  onTap: _handleVersionTap,
                  child: DsStatusPill(
                    label: 'v${widget.version} · $platformName',
                    icon: Icons.verified_outlined,
                    tabular: true,
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 16),
          DsSurface(
            elevated: false,
            radius: 18,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                DsSectionHeader(title: widget.specsHeading),
                const SizedBox(height: 12),
                for (final entry in widget.specs.entries)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 5),
                    child: Row(
                      children: [
                        Expanded(
                          flex: 2,
                          child: Text(
                            entry.key,
                            style: TextStyle(
                              color: spec.subtextColor,
                              fontSize: 12.5,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ),
                        Expanded(
                          flex: 3,
                          child: Text(
                            entry.value,
                            style: spec.tabular(
                              TextStyle(color: spec.textColor, fontSize: 13),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 16),
          DsSurface(
            elevated: false,
            radius: 18,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                DsSectionHeader(title: widget.creditsHeading),
                const SizedBox(height: 12),
                for (final credit in widget.credits)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 6),
                    child: Row(
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                credit.name,
                                style: TextStyle(
                                  color: spec.textColor,
                                  fontSize: 13.5,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              Text(
                                credit.role,
                                style: TextStyle(
                                  color: spec.subtextColor,
                                  fontSize: 12,
                                ),
                              ),
                            ],
                          ),
                        ),
                        DsStatusPill(
                          label: credit.license,
                          icon: Icons.balance_rounded,
                          color: spec.subtextColor,
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
          if (widget.easterEggs != null && widget.easterEggs!.totalCount > 0) ...[
            const SizedBox(height: 14),
            ListenableBuilder(
              listenable: widget.easterEggs!,
              builder: (_, _) => Align(
                alignment: Alignment.centerRight,
                child: DsStatusPill(
                  label:
                      '${widget.secretsLabel}: ${widget.easterEggs!.discoveredCount}/${widget.easterEggs!.totalCount}',
                  icon: Icons.auto_awesome_rounded,
                  tabular: true,
                  color: spec.subtextColor,
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
