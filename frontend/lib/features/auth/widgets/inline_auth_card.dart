import 'package:material_ui/material_ui.dart';

import '../../../core/auth/session_controller.dart';
import '../../../core/l10n/locale_controller.dart';
import '../../../design_system/design_system.dart';

/// Calm inline server connection & sign-in panel (NO modal popup!):
/// slides smoothly via `DsSlideReveal` above the composer or inside Settings -> Account.
class InlineAuthCard extends StatefulWidget {
  const InlineAuthCard({
    super.key,
    required this.session,
    this.onSignedIn,
    this.onDismiss,
  });

  final SessionController session;
  final VoidCallback? onSignedIn;
  final VoidCallback? onDismiss;

  @override
  State<InlineAuthCard> createState() => _InlineAuthCardState();
}

class _InlineAuthCardState extends State<InlineAuthCard> {
  late final TextEditingController _urlCtrl = TextEditingController(
    text: widget.session.serverUrl,
  );
  final TextEditingController _userCtrl = TextEditingController(text: 'admin');
  final TextEditingController _passCtrl = TextEditingController();
  bool _rememberMe = true;

  @override
  void dispose() {
    _urlCtrl.dispose();
    _userCtrl.dispose();
    _passCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final ok = await widget.session.login(
      serverUrl: _urlCtrl.text,
      username: _userCtrl.text,
      password: _passCtrl.text,
      rememberMe: _rememberMe,
    );
    if (ok && mounted) {
      _passCtrl.clear();
      widget.onSignedIn?.call();
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.ds;
    final l10n = context.l10n;

    return ListenableBuilder(
      listenable: widget.session,
      builder: (context, _) {
        final s = widget.session;
        final online = s.connectionState == ServerConnectionState.online;

        return DsSurface(
          radius: 18,
          padding: const EdgeInsets.all(16),
          borderColor: spec.accentColor.withValues(alpha: 0.45),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                children: [
                  Icon(Icons.dns_outlined, size: 18, color: spec.accentColor),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      l10n.authPanelTitle,
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 14,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                  DsStatusPill(
                    icon: online
                        ? Icons.check_circle_outline_rounded
                        : Icons.cloud_off_rounded,
                    color: online ? spec.successColor : spec.warningColor,
                    label: online ? l10n.authServerOnline : l10n.authServerOffline,
                  ),
                  if (widget.onDismiss != null) ...[
                    const SizedBox(width: 6),
                    DsIconButton(
                      icon: Icons.close_rounded,
                      size: 16,
                      onPressed: widget.onDismiss,
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 12),
              Row(
                children: [
                  Expanded(
                    child: DsTextField(
                      controller: _urlCtrl,
                      label: l10n.authServerUrlLabel,
                      hint: 'http://127.0.0.1:8000',
                      prefixIcon: Icons.link_rounded,
                    ),
                  ),
                  const SizedBox(width: 8),
                  Padding(
                    padding: const EdgeInsets.only(top: 18),
                    child: DsButton(
                      label: l10n.authTestConnection,
                      compact: true,
                      onPressed: () => s.checkServerHealth(_urlCtrl.text),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(
                    child: DsTextField(
                      controller: _userCtrl,
                      label: l10n.authUsernameLabel,
                      prefixIcon: Icons.person_outline_rounded,
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: DsTextField(
                      controller: _passCtrl,
                      label: l10n.authPasswordLabel,
                      obscureText: true,
                      prefixIcon: Icons.lock_outline_rounded,
                      onSubmitted: (_) => _submit(),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              if (s.errorMessage != null) ...[
                Text(
                  s.errorMessage!,
                  style: TextStyle(color: spec.dangerColor, fontSize: 12),
                ),
                const SizedBox(height: 8),
              ],
              Row(
                children: [
                  DsSwitch(
                    value: _rememberMe,
                    label: l10n.authRememberMe,
                    onChanged: (v) => setState(() => _rememberMe = v),
                  ),
                  const Spacer(),
                  DsButton(
                    label: l10n.authSignInButton,
                    icon: Icons.login_rounded,
                    variant: DsButtonVariant.primary,
                    loading: s.isBusy,
                    onPressed: _submit,
                  ),
                ],
              ),
            ],
          ),
        );
      },
    );
  }
}
