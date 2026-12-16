import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../../data/services/ratatosk_api_client.dart';
import '../../../domain/models/app_theme_spec.dart';
import '../../../domain/models/user_session.dart';
import '../l10n/locale_controller.dart';

class DockerDeployDialog extends StatefulWidget {
  const DockerDeployDialog({
    super.key,
    required this.session,
    required this.api,
    required this.capabilities,
  });

  final UserSession session;
  final RatatoskApiClient api;
  final Map<String, dynamic> capabilities;

  @override
  State<DockerDeployDialog> createState() => _DockerDeployDialogState();
}

class _DockerDeployDialogState extends State<DockerDeployDialog> {
  late final List<Map<String, dynamic>> _presets;
  String? _selectedPresetId;

  String _engine = 'vllm';
  final TextEditingController _modelCtrl = TextEditingController();
  final TextEditingController _idCtrl = TextEditingController();
  final TextEditingController _portCtrl = TextEditingController();
  final TextEditingController _ctxCtrl = TextEditingController(text: '8192');
  final TextEditingController _quantCtrl = TextEditingController();
  final TextEditingController _parserCtrl = TextEditingController();
  final TextEditingController _apiKeyCtrl = TextEditingController();
  final TextEditingController _hfTokenCtrl = TextEditingController();
  final TextEditingController _dockerHostCtrl = TextEditingController();

  double _gpuUtil = 0.85;
  bool _useGpu = true;
  bool _supportsTools = true;
  bool _showAdvanced = false;

  bool _isSubmitting = false;
  String? _submitError;
  Map<String, dynamic>? _activeJob;
  Timer? _pollTimer;
  final ScrollController _logsScrollCtrl = ScrollController();

  bool get _gpuReady => widget.capabilities['gpu_passthrough_ready'] == true;

  @override
  void initState() {
    super.initState();
    _presets =
        ((widget.capabilities['presets'] as List<dynamic>?) ?? const [])
            .whereType<Map<String, dynamic>>()
            .toList();
    _useGpu = _gpuReady;

    if (_presets.isNotEmpty) {
      // Pick first preset matching GPU readiness (e.g. vLLM AWQ if GPU ready, else Ollama 7B/3B)
      final initial = _gpuReady
          ? _presets.first
          : _presets.firstWhere(
              (p) => p['supports_cpu'] == true,
              orElse: () => _presets.first,
            );
      _applyPreset(initial);
    }
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    _modelCtrl.dispose();
    _idCtrl.dispose();
    _portCtrl.dispose();
    _ctxCtrl.dispose();
    _quantCtrl.dispose();
    _parserCtrl.dispose();
    _apiKeyCtrl.dispose();
    _hfTokenCtrl.dispose();
    _dockerHostCtrl.dispose();
    _logsScrollCtrl.dispose();
    super.dispose();
  }

  void _applyPreset(Map<String, dynamic> preset) {
    final eng = (preset['engine'] as String?) ?? 'vllm';
    final supportsCpu = preset['supports_cpu'] == true;
    setState(() {
      _selectedPresetId = preset['id'] as String?;
      _engine = eng;
      _modelCtrl.text = (preset['model'] as String?) ?? '';
      _idCtrl.text = (preset['id'] as String?) ?? eng;
      _ctxCtrl.text = ((preset['context_window'] as num?)?.toInt() ?? 8192)
          .toString();
      _gpuUtil = (preset['gpu_memory_utilization'] as num?)?.toDouble() ?? 0.85;
      _quantCtrl.text = (preset['quantization'] as String?) ?? '';
      _parserCtrl.text = (preset['tool_call_parser'] as String?) ?? '';
      _useGpu = _gpuReady || !supportsCpu;
      _submitError = null;
    });
  }

  Future<void> _startDeploy() async {
    final model = _modelCtrl.text.trim();
    if (model.isEmpty) return;

    setState(() {
      _isSubmitting = true;
      _submitError = null;
    });

    try {
      final port = int.tryParse(_portCtrl.text.trim());
      final ctx = int.tryParse(_ctxCtrl.text.trim()) ?? 8192;
      final payload = <String, dynamic>{
        'engine': _engine,
        'model': model,
        if (_idCtrl.text.trim().isNotEmpty) 'provider_id': _idCtrl.text.trim(),
        'host_port': ?port,
        'use_gpu': _useGpu,
        'context_window': ctx,
        'gpu_memory_utilization': _gpuUtil,
        if (_quantCtrl.text.trim().isNotEmpty)
          'quantization': _quantCtrl.text.trim(),
        if (_parserCtrl.text.trim().isNotEmpty)
          'tool_call_parser': _parserCtrl.text.trim(),
        'supports_tools': _supportsTools,
        if (_apiKeyCtrl.text.trim().isNotEmpty)
          'api_key': _apiKeyCtrl.text.trim(),
        if (_hfTokenCtrl.text.trim().isNotEmpty)
          'hf_token': _hfTokenCtrl.text.trim(),
        if (_dockerHostCtrl.text.trim().isNotEmpty)
          'docker_host': _dockerHostCtrl.text.trim(),
      };

      final job = await widget.api.deployDockerServer(widget.session, payload);
      if (!mounted) return;
      setState(() => _activeJob = job);
      _startPolling(job['job_id'] as String);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _submitError = e.toString().replaceFirst('Exception: ', '');
      });
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  void _startPolling(String jobId) {
    _pollTimer?.cancel();
    _pollTimer = Timer.periodic(const Duration(milliseconds: 1500), (_) async {
      try {
        final updated = await widget.api.getDockerDeployJob(
          widget.session,
          jobId,
        );
        if (!mounted) return;
        setState(() => _activeJob = updated);
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (_logsScrollCtrl.hasClients) {
            _logsScrollCtrl.jumpTo(_logsScrollCtrl.position.maxScrollExtent);
          }
        });
        final st = (updated['status'] as String?) ?? '';
        if (st == 'ready' || st == 'failed') {
          _pollTimer?.cancel();
        }
      } catch (_) {}
    });
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;

    if (_activeJob != null) {
      return _buildLiveJobConsole(spec, l10n);
    }

    final installHint = widget.capabilities['install_hint'] as String?;
    final warnings =
        ((widget.capabilities['warnings'] as List<dynamic>?) ?? const [])
            .map((e) => e.toString())
            .toList();

    return AlertDialog(
      backgroundColor: spec.surfaceColor,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: spec.borderColor),
      ),
      title: Row(
        children: [
          Icon(Icons.rocket_launch_rounded, size: 19, color: spec.accentColor),
          const SizedBox(width: 9),
          Text(
            l10n.dockerDeployTitle,
            style: TextStyle(
              color: spec.textColor,
              fontSize: 16,
              fontWeight: FontWeight.w700,
            ),
          ),
        ],
      ),
      content: SizedBox(
        width: 560,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (warnings.isNotEmpty) ...[
                _WarningBanner(
                  message: warnings.first,
                  installHint: installHint,
                ),
                const SizedBox(height: 12),
              ],
              Text(
                l10n.dockerPresetsLabel,
                style: TextStyle(
                  color: spec.subtextColor,
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: _presets.map((preset) {
                  final id = preset['id'] as String;
                  final selected = _selectedPresetId == id;
                  final vram = preset['estimated_vram_gb'];
                  return ChoiceChip(
                    selected: selected,
                    label: Text(
                      '${preset['label']} (~${vram}Go)',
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
              const SizedBox(height: 14),
              Row(
                children: [
                  Expanded(
                    flex: 2,
                    child: DropdownButtonFormField<String>(
                      initialValue: _engine,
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
                      ],
                      onChanged: (v) {
                        if (v != null) setState(() => _engine = v);
                      },
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    flex: 4,
                    child: _DialogInput(
                      controller: _modelCtrl,
                      label: l10n.dockerModelField,
                      hint: _engine == 'ollama'
                          ? 'qwen2.5:7b'
                          : 'Qwen/Qwen2.5-7B-Instruct-AWQ',
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(
                    flex: 2,
                    child: _DialogInput(
                      controller: _idCtrl,
                      label: l10n.adminProviderIdField,
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: _DialogInput(
                      controller: _portCtrl,
                      label: l10n.dockerPortField,
                      hint: 'auto',
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: _DialogInput(
                      controller: _ctxCtrl,
                      label: 'Context',
                      hint: '8192',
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
                  l10n.dockerUseGpuToggle,
                  style: TextStyle(color: spec.textColor, fontSize: 12.5),
                ),
                subtitle: Text(
                  _gpuReady
                      ? l10n.dockerGpuReadySub
                      : l10n.dockerGpuNotReadySub,
                  style: TextStyle(color: spec.subtextColor, fontSize: 11),
                ),
                value: _useGpu,
                onChanged: (v) => setState(() => _useGpu = v),
              ),
              if (_engine == 'vllm' && _useGpu) ...[
                Row(
                  children: [
                    Text(
                      'VRAM (${(_gpuUtil * 100).round()}%)',
                      style: TextStyle(color: spec.subtextColor, fontSize: 12),
                    ),
                    Expanded(
                      child: Slider(
                        value: _gpuUtil,
                        min: 0.4,
                        max: 0.95,
                        divisions: 11,
                        activeColor: spec.accentColor,
                        onChanged: (v) => setState(() => _gpuUtil = v),
                      ),
                    ),
                  ],
                ),
              ],
              TextButton.icon(
                style: TextButton.styleFrom(
                  padding: EdgeInsets.zero,
                  foregroundColor: spec.accentColor,
                ),
                onPressed: () =>
                    setState(() => _showAdvanced = !_showAdvanced),
                icon: Icon(
                  _showAdvanced
                      ? Icons.expand_less_rounded
                      : Icons.expand_more_rounded,
                  size: 18,
                ),
                label: Text(
                  l10n.dockerAdvancedOptions,
                  style: const TextStyle(fontSize: 12),
                ),
              ),
              if (_showAdvanced) ...[
                const SizedBox(height: 6),
                Row(
                  children: [
                    Expanded(
                      child: _DialogInput(
                        controller: _quantCtrl,
                        label: 'Quantization (ex: awq_marlin)',
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: _DialogInput(
                        controller: _parserCtrl,
                        label: 'Tool parser (ex: hermes)',
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: _DialogInput(
                        controller: _apiKeyCtrl,
                        label: l10n.adminProviderApiKeyField,
                        obscureText: true,
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: _DialogInput(
                        controller: _hfTokenCtrl,
                        label: 'HF_TOKEN (optionnel)',
                        obscureText: true,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                _DialogInput(
                  controller: _dockerHostCtrl,
                  label: 'DOCKER_HOST (vide = local, ou ssh://user@ip)',
                ),
                SwitchListTile.adaptive(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  activeTrackColor: spec.accentColor,
                  title: Text(
                    l10n.adminProviderToolsToggle,
                    style: TextStyle(color: spec.textColor, fontSize: 12),
                  ),
                  value: _supportsTools,
                  onChanged: (v) => setState(() => _supportsTools = v),
                ),
              ],
              if (_submitError != null) ...[
                const SizedBox(height: 10),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: Colors.redAccent.withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Text(
                    _submitError!,
                    style: const TextStyle(
                      color: Colors.redAccent,
                      fontSize: 12,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _isSubmitting ? null : () => Navigator.of(context).pop(false),
          child: Text(
            l10n.commonCancel,
            style: TextStyle(color: spec.subtextColor),
          ),
        ),
        FilledButton.icon(
          style: FilledButton.styleFrom(
            backgroundColor: spec.accentColor,
            foregroundColor: Colors.white,
          ),
          onPressed: _isSubmitting ? null : _startDeploy,
          icon: _isSubmitting
              ? const SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: Colors.white,
                  ),
                )
              : const Icon(Icons.rocket_launch_rounded, size: 16),
          label: Text(l10n.dockerLaunchButton),
        ),
      ],
    );
  }

  Widget _buildLiveJobConsole(AppThemeSpec spec, dynamic l10n) {
    final job = _activeJob!;
    final status = (job['status'] as String?) ?? 'queued';
    final error = job['error'] as String?;
    final logs = ((job['logs'] as List<dynamic>?) ?? const [])
        .map((e) => e.toString())
        .toList();
    final isDone = status == 'ready' || status == 'failed';
    final isReady = status == 'ready';
    final statusColor = isReady
        ? const Color(0xFF10B981)
        : (status == 'failed' ? Colors.redAccent : spec.accentColor);

    return AlertDialog(
      backgroundColor: spec.surfaceColor,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: spec.borderColor),
      ),
      title: Row(
        children: [
          if (!isDone)
            SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(
                strokeWidth: 2,
                color: spec.accentColor,
              ),
            )
          else
            Icon(
              isReady ? Icons.check_circle_rounded : Icons.error_outline_rounded,
              color: statusColor,
              size: 20,
            ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              '${job['container_name']} — ${status.toUpperCase()}',
              style: TextStyle(
                color: spec.textColor,
                fontSize: 15,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ],
      ),
      content: SizedBox(
        width: 580,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '${job['engine']} • ${job['model']} • ${job['base_url']}',
              style: TextStyle(
                color: spec.subtextColor,
                fontSize: 12,
                fontFamily: 'monospace',
              ),
            ),
            const SizedBox(height: 10),
            Container(
              height: 270,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: Colors.black.withValues(alpha: 0.78),
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: spec.borderColor),
              ),
              child: SingleChildScrollView(
                controller: _logsScrollCtrl,
                child: SelectableText(
                  logs.isEmpty ? 'Initialisation...' : logs.join('\n'),
                  style: const TextStyle(
                    color: Color(0xFFE2E8F0),
                    fontSize: 11.5,
                    fontFamily: 'monospace',
                    height: 1.38,
                  ),
                ),
              ),
            ),
            if (error != null && error.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(
                error,
                style: const TextStyle(
                  color: Colors.redAccent,
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ],
        ),
      ),
      actions: [
        FilledButton(
          style: FilledButton.styleFrom(
            backgroundColor: isReady ? const Color(0xFF10B981) : spec.accentColor,
            foregroundColor: Colors.white,
          ),
          onPressed: () => Navigator.of(context).pop(isReady),
          child: Text(isDone ? l10n.settingsClose : l10n.dockerRunInBackground),
        ),
      ],
    );
  }
}

class DockerLogsDialog extends StatelessWidget {
  const DockerLogsDialog({
    super.key,
    required this.containerName,
    required this.lines,
  });

  final String containerName;
  final List<String> lines;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    return AlertDialog(
      backgroundColor: spec.surfaceColor,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: spec.borderColor),
      ),
      title: Text(
        'Logs — $containerName',
        style: TextStyle(
          color: spec.textColor,
          fontSize: 15,
          fontWeight: FontWeight.w700,
        ),
      ),
      content: SizedBox(
        width: 600,
        height: 340,
        child: Container(
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: Colors.black.withValues(alpha: 0.8),
            borderRadius: BorderRadius.circular(10),
          ),
          child: SingleChildScrollView(
            child: SelectableText(
              lines.isEmpty ? '(Aucun log)' : lines.join('\n'),
              style: const TextStyle(
                color: Color(0xFFE2E8F0),
                fontSize: 11.5,
                fontFamily: 'monospace',
                height: 1.35,
              ),
            ),
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(
            context.l10n.settingsClose,
            style: TextStyle(color: spec.accentColor),
          ),
        ),
      ],
    );
  }
}

class _WarningBanner extends StatelessWidget {
  const _WarningBanner({required this.message, this.installHint});

  final String message;
  final String? installHint;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: const Color(0xFFF59E0B).withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: const Color(0xFFF59E0B).withValues(alpha: 0.45),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            message,
            style: const TextStyle(
              color: Color(0xFFF59E0B),
              fontSize: 11.8,
              height: 1.35,
            ),
          ),
          if (installHint != null && installHint!.isNotEmpty) ...[
            const SizedBox(height: 6),
            Row(
              children: [
                Expanded(
                  child: SelectableText(
                    installHint!,
                    style: const TextStyle(
                      color: Color(0xFFFDE68A),
                      fontSize: 10.8,
                      fontFamily: 'monospace',
                    ),
                  ),
                ),
                IconButton(
                  tooltip: 'Copy',
                  visualDensity: VisualDensity.compact,
                  onPressed: () =>
                      Clipboard.setData(ClipboardData(text: installHint!)),
                  icon: const Icon(
                    Icons.copy_rounded,
                    size: 15,
                    color: Color(0xFFF59E0B),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _DialogInput extends StatelessWidget {
  const _DialogInput({
    required this.controller,
    required this.label,
    this.hint,
    this.obscureText = false,
  });

  final TextEditingController controller;
  final String label;
  final String? hint;
  final bool obscureText;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    return TextField(
      controller: controller,
      obscureText: obscureText,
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
