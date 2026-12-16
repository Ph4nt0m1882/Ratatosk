import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../../data/services/ratatosk_api_client.dart';
import '../../../domain/models/app_theme_spec.dart';
import '../../../domain/models/user_session.dart';
import '../l10n/locale_controller.dart';
import 'docker_deploy_dialog.dart';

class _ProviderPreset {
  const _ProviderPreset({
    required this.id,
    required this.displayName,
    required this.baseUrl,
    required this.engineType,
    required this.label,
  });

  final String id;
  final String displayName;
  final String baseUrl;
  final String engineType;
  final String label;
}

const List<_ProviderPreset> _kProviderPresets = [
  _ProviderPreset(
    id: 'vllm',
    displayName: 'vLLM Local',
    baseUrl: 'http://localhost:8001/v1',
    engineType: 'vllm',
    label: 'vLLM',
  ),
  _ProviderPreset(
    id: 'ollama',
    displayName: 'Ollama',
    baseUrl: 'http://localhost:11434/v1',
    engineType: 'ollama',
    label: 'Ollama',
  ),
  _ProviderPreset(
    id: 'llama-cpp',
    displayName: 'llama.cpp',
    baseUrl: 'http://localhost:8080/v1',
    engineType: 'llama_cpp',
    label: 'llama.cpp',
  ),
  _ProviderPreset(
    id: 'openrouter',
    displayName: 'OpenRouter',
    baseUrl: 'https://openrouter.ai/api/v1',
    engineType: 'openrouter',
    label: 'OpenRouter',
  ),
  _ProviderPreset(
    id: 'openai-compatible',
    displayName: 'OpenAI Compatible',
    baseUrl: 'http://localhost:8001/v1',
    engineType: 'generic',
    label: 'Generic',
  ),
];

class OpenAiProvidersAdminTab extends StatefulWidget {
  const OpenAiProvidersAdminTab({
    super.key,
    required this.session,
    required this.api,
    required this.providers,
    required this.onReload,
    required this.onFeedback,
  });

  final UserSession session;
  final RatatoskApiClient api;
  final List<Map<String, dynamic>> providers;
  final Future<void> Function() onReload;
  final void Function(String message, {bool isError}) onFeedback;

  @override
  State<OpenAiProvidersAdminTab> createState() =>
      _OpenAiProvidersAdminTabState();
}

class _OpenAiProvidersAdminTabState extends State<OpenAiProvidersAdminTab> {
  final Map<String, Map<String, dynamic>> _testResults = {};
  final Set<String> _testingIds = {};
  final Set<String> _busyContainers = {};

  Map<String, dynamic>? _dockerCaps;
  List<Map<String, dynamic>> _dockerContainers = const [];
  bool _loadingDocker = false;

  bool get _isOnline => widget.session.accessToken != 'demo_preview_token';

  @override
  void initState() {
    super.initState();
    if (_isOnline) {
      _loadDockerStatus();
    }
  }

  Future<void> _loadDockerStatus() async {
    if (!_isOnline) return;
    setState(() => _loadingDocker = true);
    try {
      final res = await Future.wait([
        widget.api.getDockerCapabilities(widget.session),
        widget.api.listDockerContainers(widget.session),
      ]);
      if (!mounted) return;
      final caps = res[0];
      final contResp = res[1];
      setState(() {
        _dockerCaps = caps;
        _dockerContainers =
            ((contResp['containers'] as List<dynamic>?) ?? const [])
                .whereType<Map<String, dynamic>>()
                .toList();
      });
    } catch (_) {
      // Non-fatal if Docker endpoint fails
    } finally {
      if (mounted) setState(() => _loadingDocker = false);
    }
  }

  Future<void> _openDockerDeployDialog() async {
    final caps = _dockerCaps ??
        await widget.api.getDockerCapabilities(widget.session);
    if (!mounted) return;
    final deployed = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => DockerDeployDialog(
        session: widget.session,
        api: widget.api,
        capabilities: caps,
      ),
    );
    await _loadDockerStatus();
    if (deployed == true) {
      widget.onFeedback('Serveur Docker déployé et connecté à Ratatosk !');
      await widget.onReload();
    }
  }

  Future<void> _containerAction(
    String containerName,
    String action,
  ) async {
    if (_busyContainers.contains(containerName)) return;
    setState(() => _busyContainers.add(containerName));
    try {
      if (action == 'start') {
        await widget.api.startDockerContainer(widget.session, containerName);
        widget.onFeedback('Conteneur $containerName démarré.');
      } else if (action == 'stop') {
        await widget.api.stopDockerContainer(widget.session, containerName);
        widget.onFeedback('Conteneur $containerName arrêté.');
      } else if (action == 'remove') {
        await widget.api.removeDockerContainer(widget.session, containerName);
        widget.onFeedback('Conteneur $containerName supprimé.');
      } else if (action == 'logs') {
        final lines = await widget.api.getDockerContainerLogs(
          widget.session,
          containerName,
        );
        if (mounted) {
          await showDialog<void>(
            context: context,
            builder: (_) => DockerLogsDialog(
              containerName: containerName,
              lines: lines,
            ),
          );
        }
        return;
      }
      await _loadDockerStatus();
      await widget.onReload();
    } catch (e) {
      widget.onFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    } finally {
      if (mounted) setState(() => _busyContainers.remove(containerName));
    }
  }

  Future<void> _runTestForExisting(Map<String, dynamic> providerCfg) async {
    final id = (providerCfg['id'] as String?) ?? '';
    if (id.isEmpty || _testingIds.contains(id)) return;

    setState(() => _testingIds.add(id));
    try {
      final res = await widget.api.testOpenAiCompatibleProvider(
        widget.session,
        {'provider_id': id},
      );
      if (!mounted) return;
      setState(() => _testResults[id] = res);
      final ok = res['ok'] == true;
      final count = (res['models_count'] as num?)?.toInt() ?? 0;
      final ms = res['latency_ms'] ?? 0;
      if (ok) {
        widget.onFeedback(
          '${providerCfg['display_name'] ?? id} OK — $count modèle(s) détecté(s) (${ms}ms).',
        );
      } else {
        widget.onFeedback(
          '${providerCfg['display_name'] ?? id} : ${res['error'] ?? 'Connexion échouée'}',
          isError: true,
        );
      }
    } catch (e) {
      widget.onFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    } finally {
      if (mounted) {
        setState(() => _testingIds.remove(id));
      }
    }
  }

  Future<void> _toggleEnabled(Map<String, dynamic> providerCfg) async {
    final id = (providerCfg['id'] as String?) ?? '';
    final enabled = (providerCfg['enabled'] as bool?) ?? true;
    try {
      await widget.api.updateOpenAiCompatibleProvider(
        widget.session,
        id,
        {'enabled': !enabled},
      );
      await widget.onReload();
    } catch (e) {
      widget.onFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    }
  }

  Future<void> _deleteProvider(Map<String, dynamic> providerCfg) async {
    final id = (providerCfg['id'] as String?) ?? '';
    try {
      await widget.api.deleteOpenAiCompatibleProvider(widget.session, id);
      _testResults.remove(id);
      widget.onFeedback('Serveur "$id" supprimé.');
      await widget.onReload();
    } catch (e) {
      widget.onFeedback(
        e.toString().replaceFirst('Exception: ', ''),
        isError: true,
      );
    }
  }

  Future<void> _openEditor({Map<String, dynamic>? existing}) async {
    final isEdit = existing != null;
    final saved = await showDialog<bool>(
      context: context,
      builder: (_) => _ProviderEditorDialog(
        session: widget.session,
        api: widget.api,
        existing: existing,
      ),
    );
    if (saved == true) {
      widget.onFeedback(
        isEdit
            ? 'Serveur OpenAI-compatible mis à jour.'
            : 'Serveur OpenAI-compatible ajouté.',
      );
      await widget.onReload();
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    l10n.adminProvidersHeader,
                    style: TextStyle(
                      color: spec.textColor,
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 3),
                  Text(
                    l10n.adminProvidersSubtitle,
                    style: TextStyle(
                      color: spec.subtextColor,
                      fontSize: 12,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(width: 10),
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                foregroundColor: spec.accentColor,
                side: BorderSide(color: spec.accentColor.withValues(alpha: 0.55)),
                padding:
                    const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(10),
                ),
              ),
              onPressed: (_dockerCaps?['docker_available'] == false)
                  ? null
                  : _openDockerDeployDialog,
              icon: const Icon(Icons.rocket_launch_rounded, size: 16),
              label: Text(
                l10n.dockerDeployButton,
                style: const TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
            const SizedBox(width: 8),
            FilledButton.icon(
              style: FilledButton.styleFrom(
                backgroundColor: spec.accentColor,
                foregroundColor: Colors.white,
                padding:
                    const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(10),
                ),
              ),
              onPressed: () => _openEditor(),
              icon: const Icon(Icons.add_rounded, size: 17),
              label: Text(
                l10n.adminProvidersAddButton,
                style: const TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
        if (_dockerCaps != null) ...[
          const SizedBox(height: 12),
          _DockerCapabilitiesBanner(
            capabilities: _dockerCaps!,
            isLoading: _loadingDocker,
            onRefresh: _loadDockerStatus,
          ),
        ],
        if (_dockerContainers.isNotEmpty) ...[
          const SizedBox(height: 14),
          Text(
            l10n.dockerManagedContainersHeader(_dockerContainers.length),
            style: TextStyle(
              color: spec.textColor,
              fontSize: 13,
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 8),
          ..._dockerContainers.map((c) {
            final name = (c['container_name'] as String?) ?? '';
            return _DockerContainerCard(
              container: c,
              isBusy: _busyContainers.contains(name),
              onStart: () => _containerAction(name, 'start'),
              onStop: () => _containerAction(name, 'stop'),
              onLogs: () => _containerAction(name, 'logs'),
              onRemove: () => _containerAction(name, 'remove'),
            );
          }),
        ],
        const SizedBox(height: 14),
        if (widget.providers.isEmpty)
          Container(
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(
              color: spec.headerColor.withValues(alpha: 0.42),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: spec.borderColor),
            ),
            child: Column(
              children: [
                Icon(
                  Icons.dns_outlined,
                  size: 28,
                  color: spec.subtextColor.withValues(alpha: 0.7),
                ),
                const SizedBox(height: 8),
                Text(
                  l10n.adminProvidersEmpty,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    color: spec.subtextColor,
                    fontSize: 12.5,
                    height: 1.4,
                  ),
                ),
              ],
            ),
          )
        else
          ...widget.providers.map((cfg) {
            final id = (cfg['id'] as String?) ?? '';
            return _ProviderCard(
              config: cfg,
              isTesting: _testingIds.contains(id),
              testResult: _testResults[id],
              onTest: () => _runTestForExisting(cfg),
              onToggle: () => _toggleEnabled(cfg),
              onEdit: () => _openEditor(existing: cfg),
              onDelete: () => _deleteProvider(cfg),
            );
          }),
      ],
    );
  }
}

class _ProviderCard extends StatelessWidget {
  const _ProviderCard({
    required this.config,
    required this.isTesting,
    required this.testResult,
    required this.onTest,
    required this.onToggle,
    required this.onEdit,
    required this.onDelete,
  });

  final Map<String, dynamic> config;
  final bool isTesting;
  final Map<String, dynamic>? testResult;
  final VoidCallback onTest;
  final VoidCallback onToggle;
  final VoidCallback onEdit;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;

    final id = (config['id'] as String?) ?? '';
    final displayName = (config['display_name'] as String?) ?? id;
    final baseUrl = (config['base_url'] as String?) ?? '';
    final engineType = (config['engine_type'] as String?) ?? 'generic';
    final enabled = (config['enabled'] as bool?) ?? true;
    final hasApiKey = (config['has_api_key'] as bool?) ?? false;
    final supportsTools = (config['supports_tools'] as bool?) ?? true;
    final supportsVision = (config['supports_vision'] as bool?) ?? true;

    final testOk = testResult?['ok'] == true;
    final testModels = ((testResult?['models'] as List<dynamic>?) ?? const [])
        .map((e) => e.toString())
        .toList();

    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.fromLTRB(14, 12, 10, 12),
      decoration: BoxDecoration(
        color: spec.headerColor.withValues(alpha: enabled ? 0.45 : 0.22),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: testResult != null
              ? (testOk
                  ? const Color(0xFF10B981).withValues(alpha: 0.55)
                  : Colors.redAccent.withValues(alpha: 0.55))
              : spec.borderColor,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                Icons.dns_rounded,
                size: 17,
                color: enabled ? spec.accentColor : spec.subtextColor,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Flexible(
                          child: Text(
                            displayName,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              color: spec.textColor,
                              fontSize: 13.5,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        _BadgePill(
                          label: engineType.toUpperCase(),
                          color: spec.accentColor,
                        ),
                        const SizedBox(width: 6),
                        _BadgePill(
                          label: id,
                          color: const Color(0xFF64748B),
                        ),
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      baseUrl,
                      style: TextStyle(
                        color: spec.subtextColor,
                        fontSize: 11.5,
                        fontFamily: 'monospace',
                      ),
                    ),
                  ],
                ),
              ),
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  foregroundColor: spec.accentColor,
                  side: BorderSide(
                    color: spec.accentColor.withValues(alpha: 0.45),
                  ),
                  visualDensity: VisualDensity.compact,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 6,
                  ),
                ),
                onPressed: isTesting ? null : onTest,
                icon: isTesting
                    ? SizedBox(
                        width: 12,
                        height: 12,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: spec.accentColor,
                        ),
                      )
                    : const Icon(Icons.bolt_rounded, size: 15),
                label: Text(
                  l10n.adminProvidersTestButton,
                  style: const TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 4),
              Switch.adaptive(
                value: enabled,
                activeTrackColor: spec.accentColor,
                onChanged: (_) => onToggle(),
              ),
              IconButton(
                tooltip: l10n.custEditTooltip,
                visualDensity: VisualDensity.compact,
                onPressed: onEdit,
                icon: Icon(
                  Icons.edit_outlined,
                  size: 17,
                  color: spec.subtextColor,
                ),
              ),
              IconButton(
                tooltip: l10n.commonDelete,
                visualDensity: VisualDensity.compact,
                onPressed: onDelete,
                icon: Icon(
                  Icons.delete_outline_rounded,
                  size: 17,
                  color: spec.subtextColor,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              if (supportsTools)
                const _BadgePill(label: 'Tools', color: Color(0xFF10B981)),
              if (supportsVision)
                const _BadgePill(label: 'Vision', color: Color(0xFF38BDF8)),
              if (hasApiKey)
                const _BadgePill(label: 'API Key', color: Color(0xFFF59E0B)),
            ],
          ),
          if (testResult != null) ...[
            const SizedBox(height: 8),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
              decoration: BoxDecoration(
                color: (testOk ? const Color(0xFF10B981) : Colors.redAccent)
                    .withValues(alpha: 0.12),
                borderRadius: BorderRadius.circular(8),
              ),
              child: Text(
                testOk
                    ? '✓ ${testResult!['models_count']} modèle(s) (${testResult!['latency_ms']} ms)'
                        '${testModels.isNotEmpty ? ' : ${testModels.take(4).join(', ')}${testModels.length > 4 ? '…' : ''}' : ''}'
                    : '✕ ${testResult!['error'] ?? 'Erreur de connexion'}',
                style: TextStyle(
                  color: testOk ? const Color(0xFF10B981) : Colors.redAccent,
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _ProviderEditorDialog extends StatefulWidget {
  const _ProviderEditorDialog({
    required this.session,
    required this.api,
    this.existing,
  });

  final UserSession session;
  final RatatoskApiClient api;
  final Map<String, dynamic>? existing;

  @override
  State<_ProviderEditorDialog> createState() => _ProviderEditorDialogState();
}

class _ProviderEditorDialogState extends State<_ProviderEditorDialog> {
  late final TextEditingController _idCtrl;
  late final TextEditingController _nameCtrl;
  late final TextEditingController _urlCtrl;
  late final TextEditingController _apiKeyCtrl;
  late final TextEditingController _ctxCtrl;
  late String _engineType;
  late bool _supportsTools;
  late bool _supportsVision;
  late bool _enabled;
  bool _clearApiKey = false;

  bool _isTesting = false;
  bool _isSaving = false;
  String? _inlineFeedback;
  bool _inlineIsError = false;

  bool get _isEdit => widget.existing != null;

  @override
  void initState() {
    super.initState();
    final e = widget.existing;
    _idCtrl = TextEditingController(text: (e?['id'] as String?) ?? 'vllm');
    _nameCtrl = TextEditingController(
      text: (e?['display_name'] as String?) ?? 'vLLM Local',
    );
    _urlCtrl = TextEditingController(
      text: (e?['base_url'] as String?) ?? 'http://localhost:8001/v1',
    );
    _apiKeyCtrl = TextEditingController();
    _ctxCtrl = TextEditingController(
      text: e?['default_context_window'] != null
          ? e!['default_context_window'].toString()
          : '',
    );
    _engineType = (e?['engine_type'] as String?) ?? 'vllm';
    _supportsTools = (e?['supports_tools'] as bool?) ?? true;
    _supportsVision = (e?['supports_vision'] as bool?) ?? true;
    _enabled = (e?['enabled'] as bool?) ?? true;
  }

  @override
  void dispose() {
    _idCtrl.dispose();
    _nameCtrl.dispose();
    _urlCtrl.dispose();
    _apiKeyCtrl.dispose();
    _ctxCtrl.dispose();
    super.dispose();
  }

  void _applyPreset(_ProviderPreset preset) {
    setState(() {
      if (!_isEdit) _idCtrl.text = preset.id;
      _nameCtrl.text = preset.displayName;
      _urlCtrl.text = preset.baseUrl;
      _engineType = preset.engineType;
      _inlineFeedback = null;
    });
  }

  Future<void> _testConnection() async {
    final url = _urlCtrl.text.trim();
    if (url.isEmpty) return;
    setState(() {
      _isTesting = true;
      _inlineFeedback = null;
    });
    try {
      final payload = <String, dynamic>{
        'base_url': url,
        if (_isEdit) 'provider_id': widget.existing!['id'],
        if (_apiKeyCtrl.text.trim().isNotEmpty)
          'api_key': _apiKeyCtrl.text.trim(),
      };
      final res = await widget.api.testOpenAiCompatibleProvider(
        widget.session,
        payload,
      );
      if (!mounted) return;
      final ok = res['ok'] == true;
      final models = ((res['models'] as List<dynamic>?) ?? const [])
          .map((e) => e.toString())
          .toList();
      setState(() {
        _inlineIsError = !ok;
        _inlineFeedback = ok
            ? '✓ Connecté (${res['latency_ms']} ms) — ${res['models_count']} modèle(s)'
                '${models.isNotEmpty ? ': ${models.take(3).join(', ')}' : ''}'
            : '✕ ${res['error'] ?? 'Connexion échouée'}';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _inlineIsError = true;
        _inlineFeedback = e.toString().replaceFirst('Exception: ', '');
      });
    } finally {
      if (mounted) setState(() => _isTesting = false);
    }
  }

  Future<void> _save() async {
    final id = _idCtrl.text.trim();
    final name = _nameCtrl.text.trim();
    final url = _urlCtrl.text.trim();
    if (id.isEmpty || name.isEmpty || url.isEmpty) return;

    setState(() {
      _isSaving = true;
      _inlineFeedback = null;
    });
    try {
      final ctxVal = int.tryParse(_ctxCtrl.text.trim());
      if (_isEdit) {
        final patch = <String, dynamic>{
          'display_name': name,
          'base_url': url,
          'engine_type': _engineType,
          'enabled': _enabled,
          'supports_tools': _supportsTools,
          'supports_vision': _supportsVision,
          'clear_api_key': _clearApiKey,
          if (ctxVal != null && ctxVal > 0) 'default_context_window': ctxVal,
          if (!_clearApiKey && _apiKeyCtrl.text.trim().isNotEmpty)
            'api_key': _apiKeyCtrl.text.trim(),
        };
        await widget.api.updateOpenAiCompatibleProvider(
          widget.session,
          widget.existing!['id'] as String,
          patch,
        );
      } else {
        await widget.api.createOpenAiCompatibleProvider(
          widget.session,
          {
            'id': id,
            'display_name': name,
            'base_url': url,
            'api_key': _apiKeyCtrl.text.trim(),
            'engine_type': _engineType,
            'enabled': _enabled,
            'supports_tools': _supportsTools,
            'supports_vision': _supportsVision,
            if (ctxVal != null && ctxVal > 0) 'default_context_window': ctxVal,
          },
        );
      }
      if (mounted) Navigator.of(context).pop(true);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _inlineIsError = true;
        _inlineFeedback = e.toString().replaceFirst('Exception: ', '');
      });
    } finally {
      if (mounted) setState(() => _isSaving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final hasStoredKey = (widget.existing?['has_api_key'] as bool?) ?? false;

    return AlertDialog(
      backgroundColor: spec.surfaceColor,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: spec.borderColor),
      ),
      title: Text(
        _isEdit
            ? (widget.existing!['display_name'] as String? ?? 'Serveur IA')
            : l10n.adminProvidersAddButton,
        style: TextStyle(
          color: spec.textColor,
          fontSize: 16,
          fontWeight: FontWeight.w700,
        ),
      ),
      content: SizedBox(
        width: 500,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (!_isEdit) ...[
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: _kProviderPresets.map((preset) {
                    final selected = _engineType == preset.engineType &&
                        _idCtrl.text.trim() == preset.id;
                    return ChoiceChip(
                      selected: selected,
                      label: Text(
                        preset.label,
                        style: TextStyle(
                          fontSize: 11.5,
                          color: selected ? Colors.white : spec.textColor,
                        ),
                      ),
                      selectedColor: spec.accentColor,
                      backgroundColor: spec.headerColor.withValues(alpha: 0.5),
                      onSelected: (_) => _applyPreset(preset),
                    );
                  }).toList(),
                ),
                const SizedBox(height: 12),
              ],
              Row(
                children: [
                  Expanded(
                    flex: 2,
                    child: _EditorField(
                      controller: _idCtrl,
                      label: l10n.adminProviderIdField,
                      enabled: !_isEdit,
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    flex: 3,
                    child: _EditorField(
                      controller: _nameCtrl,
                      label: l10n.adminProviderNameField,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              _EditorField(
                controller: _urlCtrl,
                label: l10n.adminProviderUrlField,
                hint: 'http://localhost:8001/v1',
              ),
              const SizedBox(height: 10),
              _EditorField(
                controller: _apiKeyCtrl,
                label: hasStoredKey
                    ? '${l10n.adminProviderApiKeyField} (${widget.existing!['api_key_preview']})'
                    : l10n.adminProviderApiKeyField,
                obscureText: true,
              ),
              if (hasStoredKey)
                CheckboxListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  value: _clearApiKey,
                  onChanged: (v) => setState(() => _clearApiKey = v ?? false),
                  title: Text(
                    l10n.adminProviderClearKeyLabel,
                    style: TextStyle(color: spec.subtextColor, fontSize: 12),
                  ),
                ),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(
                    child: DropdownButtonFormField<String>(
                      initialValue: _engineType,
                      dropdownColor: spec.surfaceColor,
                      style: TextStyle(color: spec.textColor, fontSize: 13),
                      decoration: InputDecoration(
                        labelText: l10n.adminProviderEngineField,
                        labelStyle: TextStyle(
                          color: spec.subtextColor,
                          fontSize: 12,
                        ),
                        isDense: true,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(10),
                        ),
                      ),
                      items: const [
                        DropdownMenuItem(value: 'vllm', child: Text('vLLM')),
                        DropdownMenuItem(
                          value: 'ollama',
                          child: Text('Ollama'),
                        ),
                        DropdownMenuItem(
                          value: 'llama_cpp',
                          child: Text('llama.cpp'),
                        ),
                        DropdownMenuItem(
                          value: 'openrouter',
                          child: Text('OpenRouter'),
                        ),
                        DropdownMenuItem(
                          value: 'openai',
                          child: Text('OpenAI'),
                        ),
                        DropdownMenuItem(
                          value: 'generic',
                          child: Text('OpenAI Compatible (Generic)'),
                        ),
                      ],
                      onChanged: (v) {
                        if (v != null) setState(() => _engineType = v);
                      },
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: _EditorField(
                      controller: _ctxCtrl,
                      label: l10n.adminProviderContextField,
                      hint: 'auto (max_model_len)',
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              SwitchListTile.adaptive(
                dense: true,
                contentPadding: EdgeInsets.zero,
                activeTrackColor: spec.accentColor,
                title: Text(
                  l10n.adminProviderToolsToggle,
                  style: TextStyle(color: spec.textColor, fontSize: 12.5),
                ),
                value: _supportsTools,
                onChanged: (v) => setState(() => _supportsTools = v),
              ),
              SwitchListTile.adaptive(
                dense: true,
                contentPadding: EdgeInsets.zero,
                activeTrackColor: spec.accentColor,
                title: Text(
                  l10n.adminProviderVisionToggle,
                  style: TextStyle(color: spec.textColor, fontSize: 12.5),
                ),
                value: _supportsVision,
                onChanged: (v) => setState(() => _supportsVision = v),
              ),
              if (_inlineFeedback != null) ...[
                const SizedBox(height: 8),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: (_inlineIsError
                            ? Colors.redAccent
                            : const Color(0xFF10B981))
                        .withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Text(
                    _inlineFeedback!,
                    style: TextStyle(
                      color: _inlineIsError
                          ? Colors.redAccent
                          : const Color(0xFF10B981),
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
      actions: [
        OutlinedButton.icon(
          style: OutlinedButton.styleFrom(
            foregroundColor: spec.accentColor,
            side: BorderSide(color: spec.accentColor.withValues(alpha: 0.5)),
          ),
          onPressed: _isTesting || _isSaving ? null : _testConnection,
          icon: _isTesting
              ? SizedBox(
                  width: 13,
                  height: 13,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: spec.accentColor,
                  ),
                )
              : const Icon(Icons.bolt_rounded, size: 16),
          label: Text(l10n.adminProvidersTestButton),
        ),
        TextButton(
          onPressed: _isSaving ? null : () => Navigator.of(context).pop(false),
          child: Text(
            l10n.commonCancel,
            style: TextStyle(color: spec.subtextColor),
          ),
        ),
        FilledButton(
          style: FilledButton.styleFrom(
            backgroundColor: spec.accentColor,
            foregroundColor: Colors.white,
          ),
          onPressed: _isSaving ? null : _save,
          child: Text(l10n.commonSave),
        ),
      ],
    );
  }
}

class _EditorField extends StatelessWidget {
  const _EditorField({
    required this.controller,
    required this.label,
    this.hint,
    this.obscureText = false,
    this.enabled = true,
  });

  final TextEditingController controller;
  final String label;
  final String? hint;
  final bool obscureText;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    return TextField(
      controller: controller,
      obscureText: obscureText,
      enabled: enabled,
      style: TextStyle(color: spec.textColor, fontSize: 13),
      decoration: InputDecoration(
        labelText: label,
        hintText: hint,
        labelStyle: TextStyle(color: spec.subtextColor, fontSize: 12),
        hintStyle: TextStyle(
          color: spec.subtextColor.withValues(alpha: 0.55),
          fontSize: 12,
        ),
        isDense: true,
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
        ),
      ),
    );
  }
}

class _BadgePill extends StatelessWidget {
  const _BadgePill({required this.label, required this.color});

  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2.5),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(7),
      ),
      child: Text(
        label,
        style: TextStyle(
          color: color,
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}

class _DockerCapabilitiesBanner extends StatelessWidget {
  const _DockerCapabilitiesBanner({
    required this.capabilities,
    required this.isLoading,
    required this.onRefresh,
  });

  final Map<String, dynamic> capabilities;
  final bool isLoading;
  final VoidCallback onRefresh;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final dockerOk = capabilities['docker_available'] == true;
    final dockerVer = (capabilities['docker_version'] as String?) ?? '';
    final osName = (capabilities['os_name'] as String?) ?? '';
    final gpuReady = capabilities['gpu_passthrough_ready'] == true;
    final gpus = ((capabilities['gpus'] as List<dynamic>?) ?? const [])
        .whereType<Map<String, dynamic>>()
        .toList();
    final warnings =
        ((capabilities['warnings'] as List<dynamic>?) ?? const [])
            .map((e) => e.toString())
            .toList();
    final installHint = capabilities['install_hint'] as String?;

    final gpuSummary = gpus.isNotEmpty
        ? '${gpus.first['name']} (${((gpus.first['total_vram_mb'] as num?) ?? 0) ~/ 1024} Go VRAM)'
        : 'CPU';

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: spec.headerColor.withValues(alpha: 0.38),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: dockerOk
              ? (gpuReady
                  ? const Color(0xFF10B981).withValues(alpha: 0.4)
                  : const Color(0xFFF59E0B).withValues(alpha: 0.45))
              : Colors.redAccent.withValues(alpha: 0.45),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                dockerOk ? Icons.developer_board_rounded : Icons.warning_amber_rounded,
                size: 16,
                color: dockerOk
                    ? (gpuReady ? const Color(0xFF10B981) : const Color(0xFFF59E0B))
                    : Colors.redAccent,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  dockerOk
                      ? 'Docker $dockerVer • $osName • $gpuSummary'
                      : 'Docker indisponible ($osName)',
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              _BadgePill(
                label: gpuReady ? 'CUDA GPU Ready' : 'CPU Only',
                color: gpuReady
                    ? const Color(0xFF10B981)
                    : const Color(0xFFF59E0B),
              ),
              const SizedBox(width: 4),
              IconButton(
                visualDensity: VisualDensity.compact,
                onPressed: isLoading ? null : onRefresh,
                icon: Icon(
                  Icons.refresh_rounded,
                  size: 15,
                  color: spec.subtextColor,
                ),
              ),
            ],
          ),
          if (warnings.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              warnings.first,
              style: const TextStyle(
                color: Color(0xFFF59E0B),
                fontSize: 11.5,
                height: 1.35,
              ),
            ),
            if (installHint != null && installHint.isNotEmpty) ...[
              const SizedBox(height: 5),
              Row(
                children: [
                  Expanded(
                    child: SelectableText(
                      installHint,
                      style: TextStyle(
                        color: spec.subtextColor,
                        fontSize: 10.5,
                        fontFamily: 'monospace',
                      ),
                    ),
                  ),
                  IconButton(
                    tooltip: 'Copy',
                    visualDensity: VisualDensity.compact,
                    onPressed: () =>
                        Clipboard.setData(ClipboardData(text: installHint)),
                    icon: Icon(
                      Icons.copy_rounded,
                      size: 14,
                      color: spec.accentColor,
                    ),
                  ),
                ],
              ),
            ],
          ],
        ],
      ),
    );
  }
}

class _DockerContainerCard extends StatelessWidget {
  const _DockerContainerCard({
    required this.container,
    required this.isBusy,
    required this.onStart,
    required this.onStop,
    required this.onLogs,
    required this.onRemove,
  });

  final Map<String, dynamic> container;
  final bool isBusy;
  final VoidCallback onStart;
  final VoidCallback onStop;
  final VoidCallback onLogs;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final name = (container['container_name'] as String?) ?? '';
    final state = (container['state'] as String?) ?? 'unknown';
    final status = (container['status'] as String?) ?? state;
    final engine = (container['engine'] as String?) ?? 'generic';
    final model = (container['model'] as String?) ?? '';
    final isRunning = state == 'running';
    final stateColor = isRunning
        ? const Color(0xFF10B981)
        : (state == 'exited' ? const Color(0xFF64748B) : const Color(0xFFF59E0B));

    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
      decoration: BoxDecoration(
        color: spec.headerColor.withValues(alpha: 0.32),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: spec.borderColor),
      ),
      child: Row(
        children: [
          Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(
              color: stateColor,
              shape: BoxShape.circle,
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text(
                      name,
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 12.5,
                        fontWeight: FontWeight.w700,
                        fontFamily: 'monospace',
                      ),
                    ),
                    const SizedBox(width: 6),
                    _BadgePill(label: engine.toUpperCase(), color: spec.accentColor),
                  ],
                ),
                Text(
                  '$model • $status',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(color: spec.subtextColor, fontSize: 11),
                ),
              ],
            ),
          ),
          if (isBusy)
            SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(
                strokeWidth: 2,
                color: spec.accentColor,
              ),
            )
          else ...[
            IconButton(
              tooltip: 'Logs',
              visualDensity: VisualDensity.compact,
              onPressed: onLogs,
              icon: Icon(
                Icons.article_outlined,
                size: 17,
                color: spec.subtextColor,
              ),
            ),
            IconButton(
              tooltip: isRunning ? 'Stop' : 'Start',
              visualDensity: VisualDensity.compact,
              onPressed: isRunning ? onStop : onStart,
              icon: Icon(
                isRunning ? Icons.stop_circle_outlined : Icons.play_circle_outline_rounded,
                size: 18,
                color: isRunning ? const Color(0xFFF59E0B) : const Color(0xFF10B981),
              ),
            ),
            IconButton(
              tooltip: context.l10n.commonDelete,
              visualDensity: VisualDensity.compact,
              onPressed: onRemove,
              icon: Icon(
                Icons.delete_outline_rounded,
                size: 17,
                color: spec.subtextColor,
              ),
            ),
          ],
        ],
      ),
    );
  }
}
