import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:http/http.dart' as http;
import 'package:intl/intl.dart';
import 'package:latlong2/latlong.dart';

import '../../../../../domain/models/app_theme_spec.dart';
import '../../../../../domain/models/chat_models.dart';
import '../../../../../domain/models/instant_context_config.dart';
import '../../../../core/l10n/locale_controller.dart';
import '../../view_models/chat_view_model.dart';

enum SignalSection {
  dateTime,
  locale,
  device,
  location,
  weather,
  clipboard,
  attachments,
}

class SignalsDetailWorkspace extends StatelessWidget {
  const SignalsDetailWorkspace({
    super.key,
    required this.section,
    required this.viewModel,
    required this.onSelectSection,
    this.onPickAttachment,
  });

  final SignalSection section;
  final ChatViewModel viewModel;
  final ValueChanged<SignalSection> onSelectSection;
  final VoidCallback? onPickAttachment;

  @override
  Widget build(BuildContext context) {
    return switch (section) {
      SignalSection.dateTime => _ClockDetailPanel(viewModel: viewModel),
      SignalSection.locale => _LocaleDetailPanel(viewModel: viewModel),
      SignalSection.device => _DeviceDetailPanel(viewModel: viewModel),
      SignalSection.location => _MapLocationDetailPanel(viewModel: viewModel),
      SignalSection.weather => _WeatherDetailPanel(
          viewModel: viewModel,
          onOpenMap: () => onSelectSection(SignalSection.location),
        ),
      SignalSection.clipboard => _ClipboardDetailPanel(viewModel: viewModel),
      SignalSection.attachments => _AttachmentsDetailPanel(
          viewModel: viewModel,
          onPickAttachment: onPickAttachment,
        ),
    };
  }
}

class _StatusToggleHeader extends StatelessWidget {
  const _StatusToggleHeader({
    required this.icon,
    required this.title,
    required this.enabled,
    required this.onToggle,
  });

  final IconData icon;
  final String title;
  final bool enabled;
  final VoidCallback onToggle;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;

    return Row(
      children: [
        Icon(icon, size: 17, color: spec.accentColor),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            title,
            style: TextStyle(
              color: spec.textColor,
              fontSize: 13.5,
              fontWeight: FontWeight.w700,
            ),
          ),
        ),
        InkWell(
          borderRadius: BorderRadius.circular(999),
          onTap: onToggle,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            decoration: BoxDecoration(
              color: enabled
                  ? spec.accentColor.withValues(alpha: 0.16)
                  : spec.backgroundColor.withValues(alpha: 0.55),
              borderRadius: BorderRadius.circular(999),
              border: Border.all(
                color: enabled
                    ? spec.accentColor.withValues(alpha: 0.55)
                    : spec.borderColor,
              ),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(
                  enabled
                      ? Icons.check_circle_rounded
                      : Icons.radio_button_unchecked_rounded,
                  size: 13.5,
                  color: enabled ? spec.accentColor : spec.subtextColor,
                ),
                const SizedBox(width: 5),
                Text(
                  enabled ? l10n.signalsSharedBadge : l10n.signalsNotSharedBadge,
                  style: TextStyle(
                    color: enabled ? spec.textColor : spec.subtextColor,
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

// ==================== 1. LIVE CLOCK & TIMEZONE ====================

class _ClockDetailPanel extends StatefulWidget {
  const _ClockDetailPanel({required this.viewModel});

  final ChatViewModel viewModel;

  @override
  State<_ClockDetailPanel> createState() => _ClockDetailPanelState();
}

class _ClockDetailPanelState extends State<_ClockDetailPanel> {
  late Timer _timer;
  DateTime _now = DateTime.now();

  @override
  void initState() {
    super.initState();
    _timer = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted) {
        setState(() => _now = DateTime.now());
      }
    });
  }

  @override
  void dispose() {
    _timer.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final cfg = widget.viewModel.instantConfig;
    final localeStr = Localizations.localeOf(context).toLanguageTag();

    final hh = _now.hour.toString().padLeft(2, '0');
    final mm = _now.minute.toString().padLeft(2, '0');
    final ss = _now.second.toString().padLeft(2, '0');
    final dateFormatted = DateFormat.yMMMMEEEEd(localeStr).format(_now);
    final offset = _now.timeZoneOffset;
    final sign = offset.isNegative ? '-' : '+';
    final offH = (offset.inMinutes.abs() ~/ 60).toString().padLeft(2, '0');
    final offM = (offset.inMinutes.abs() % 60).toString().padLeft(2, '0');
    final tzLabel = '${_now.timeZoneName} • UTC$sign$offH:$offM';

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _StatusToggleHeader(
          icon: Icons.schedule_rounded,
          title: l10n.signalsDateTimeTitle,
          enabled: cfg.shareDateTime,
          onToggle: () => widget.viewModel.updateInstantConfig(
            cfg.copyWith(shareDateTime: !cfg.shareDateTime),
          ),
        ),
        const SizedBox(height: 10),
        Expanded(
          child: Container(
            decoration: BoxDecoration(
              color: spec.backgroundColor.withValues(alpha: 0.48),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: spec.borderColor),
            ),
            alignment: Alignment.center,
            padding: const EdgeInsets.all(16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.baseline,
                  textBaseline: TextBaseline.alphabetic,
                  children: [
                    Text(
                      '$hh:$mm',
                      style: TextStyle(
                        color: spec.textColor,
                        fontSize: 40,
                        fontWeight: FontWeight.w800,
                        letterSpacing: 1.2,
                      ),
                    ),
                    const SizedBox(width: 4),
                    Text(
                      ':$ss',
                      style: TextStyle(
                        color: spec.accentColor,
                        fontSize: 20,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                Text(
                  dateFormatted,
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 5,
                  ),
                  decoration: BoxDecoration(
                    color: spec.surfaceColor.withValues(alpha: 0.85),
                    borderRadius: BorderRadius.circular(999),
                    border: Border.all(color: spec.borderColor),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        Icons.public_rounded,
                        size: 14,
                        color: spec.accentColor,
                      ),
                      const SizedBox(width: 6),
                      Text(
                        tzLabel,
                        style: TextStyle(
                          color: spec.subtextColor,
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

// ==================== 2. INTERACTIVE APP LANGUAGE SELECTOR ====================

class _LocaleDetailPanel extends StatelessWidget {
  const _LocaleDetailPanel({required this.viewModel});

  final ChatViewModel viewModel;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final cfg = viewModel.instantConfig;
    final localeCtrl = LocaleControllerScope.maybeOf(context);
    final activeLang = Localizations.localeOf(context).languageCode;

    Widget buildLangCard({
      required String code,
      required String label,
      required String badge,
    }) {
      final selected = activeLang == code;
      return Expanded(
        child: Material(
          color: selected
              ? spec.accentColor.withValues(alpha: 0.16)
              : spec.backgroundColor.withValues(alpha: 0.48),
          borderRadius: BorderRadius.circular(14),
          child: InkWell(
            borderRadius: BorderRadius.circular(14),
            onTap: localeCtrl == null
                ? null
                : () => localeCtrl.setLocale(Locale(code)),
            child: Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(14),
                border: Border.all(
                  color: selected ? spec.accentColor : spec.borderColor,
                  width: selected ? 1.6 : 1.0,
                ),
              ),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 5,
                    ),
                    decoration: BoxDecoration(
                      color: spec.surfaceColor,
                      borderRadius: BorderRadius.circular(999),
                      border: Border.all(color: spec.borderColor),
                    ),
                    child: Text(
                      badge,
                      style: TextStyle(
                        color: spec.accentColor,
                        fontSize: 13,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                  const SizedBox(height: 10),
                  Text(
                    label,
                    style: TextStyle(
                      color: spec.textColor,
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _StatusToggleHeader(
          icon: Icons.translate_rounded,
          title: l10n.signalsLocaleTitle,
          enabled: cfg.shareLocale,
          onToggle: () => viewModel.updateInstantConfig(
            cfg.copyWith(shareLocale: !cfg.shareLocale),
          ),
        ),
        const SizedBox(height: 10),
        Expanded(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              buildLangCard(
                code: 'fr',
                label: l10n.languageFrench,
                badge: 'FR',
              ),
              const SizedBox(width: 12),
              buildLangCard(
                code: 'en',
                label: l10n.languageEnglish,
                badge: 'EN',
              ),
            ],
          ),
        ),
      ],
    );
  }
}

// ==================== 3. DEVICE & SCREEN INFO ====================

class _DeviceDetailPanel extends StatelessWidget {
  const _DeviceDetailPanel({required this.viewModel});

  final ChatViewModel viewModel;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final cfg = viewModel.instantConfig;
    final os = InstantContextConfig.currentOsLabel();
    final formFactor = InstantContextConfig.currentFormFactor();
    final winSize = MediaQuery.sizeOf(context);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _StatusToggleHeader(
          icon: Icons.devices_rounded,
          title: l10n.signalsDeviceTitle,
          enabled: cfg.shareDevice,
          onToggle: () => viewModel.updateInstantConfig(
            cfg.copyWith(shareDevice: !cfg.shareDevice),
          ),
        ),
        const SizedBox(height: 10),
        Expanded(
          child: Container(
            decoration: BoxDecoration(
              color: spec.backgroundColor.withValues(alpha: 0.48),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: spec.borderColor),
            ),
            alignment: Alignment.center,
            padding: const EdgeInsets.all(16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(
                  formFactor == 'mobile'
                      ? Icons.smartphone_rounded
                      : Icons.laptop_chromebook_rounded,
                  size: 38,
                  color: spec.accentColor,
                ),
                const SizedBox(height: 10),
                Text(
                  '$os • ${formFactor.toUpperCase()}',
                  style: TextStyle(
                    color: spec.textColor,
                    fontSize: 16,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                const SizedBox(height: 6),
                Text(
                  '${winSize.width.round()} × ${winSize.height.round()} px',
                  style: TextStyle(
                    color: spec.subtextColor,
                    fontSize: 12,
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

// ==================== 4. INTERACTIVE OPENSTREETMAP PIN PICKER ====================

class _MapLocationDetailPanel extends StatefulWidget {
  const _MapLocationDetailPanel({required this.viewModel});

  final ChatViewModel viewModel;

  @override
  State<_MapLocationDetailPanel> createState() =>
      _MapLocationDetailPanelState();
}

class _MapLocationDetailPanelState extends State<_MapLocationDetailPanel> {
  final MapController _mapController = MapController();
  late final TextEditingController _searchCtrl;
  Timer? _debounce;
  List<LocationSuggestion> _suggestions = const [];

  static const LatLng _defaultCenter = LatLng(48.8566, 2.3522);

  @override
  void initState() {
    super.initState();
    _searchCtrl = TextEditingController(
      text: widget.viewModel.instantConfig.displayLabel,
    );
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _searchCtrl.dispose();
    _mapController.dispose();
    super.dispose();
  }

  LatLng _currentLatLng(InstantContextConfig cfg) {
    if (cfg.latitude != null && cfg.longitude != null) {
      return LatLng(cfg.latitude!, cfg.longitude!);
    }
    return _defaultCenter;
  }

  void _onSearchChanged(String val) {
    widget.viewModel.setInstantCity(val);
    _debounce?.cancel();
    final trimmed = val.trim();
    if (trimmed.length < 2) {
      if (_suggestions.isNotEmpty) setState(() => _suggestions = const []);
      return;
    }
    _debounce = Timer(const Duration(milliseconds: 320), () async {
      final res = await widget.viewModel.searchAddressSuggestions(trimmed);
      if (mounted) setState(() => _suggestions = res);
    });
  }

  void _applySuggestion(LocationSuggestion s) {
    _debounce?.cancel();
    _searchCtrl.text = s.shortLabel;
    widget.viewModel.selectLocationSuggestion(s);
    setState(() => _suggestions = const []);
    _mapController.move(LatLng(s.latitude, s.longitude), 16.0);
  }

  Future<void> _onMapTap(TapPosition _, LatLng point) async {
    setState(() => _suggestions = const []);
    final label = await widget.viewModel.setPinFromMapTap(
      point.latitude,
      point.longitude,
    );
    if (mounted && label != null && label.isNotEmpty) {
      _searchCtrl.text = label;
    }
  }

  Future<void> _locateMe() async {
    final label = await widget.viewModel.detectApproximateLocation();
    if (!mounted) return;
    final cfg = widget.viewModel.instantConfig;
    if (label != null && label.isNotEmpty) {
      _searchCtrl.text = label;
    }
    if (cfg.latitude != null && cfg.longitude != null) {
      final targetZoom = widget.viewModel.isCoarseNetworkLocation ? 12.0 : 16.0;
      _mapController.move(LatLng(cfg.latitude!, cfg.longitude!), targetZoom);
    }
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final cfg = widget.viewModel.instantConfig;
    final hasPin = cfg.latitude != null && cfg.longitude != null;
    final center = _currentLatLng(cfg);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Top search bar + Locate button + toggle
        Row(
          children: [
            Expanded(
              child: SizedBox(
                height: 32,
                child: TextField(
                  controller: _searchCtrl,
                  style: TextStyle(color: spec.textColor, fontSize: 12),
                  onChanged: _onSearchChanged,
                  decoration: InputDecoration(
                    prefixIcon: Icon(
                      Icons.search_rounded,
                      size: 15,
                      color: spec.accentColor,
                    ),
                    prefixIconConstraints: const BoxConstraints(
                      minWidth: 30,
                      minHeight: 30,
                    ),
                    hintText: l10n.signalsCityHint,
                    hintStyle: TextStyle(
                      color: spec.subtextColor.withValues(alpha: 0.75),
                      fontSize: 11.5,
                    ),
                    isDense: true,
                    contentPadding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 7,
                    ),
                    filled: true,
                    fillColor: spec.backgroundColor.withValues(alpha: 0.65),
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(9),
                      borderSide: BorderSide(color: spec.borderColor),
                    ),
                    enabledBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(9),
                      borderSide: BorderSide(color: spec.borderColor),
                    ),
                  ),
                ),
              ),
            ),
            const SizedBox(width: 6),
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                foregroundColor: spec.accentColor,
                side: BorderSide(color: spec.borderColor),
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 7,
                ),
                minimumSize: const Size(0, 32),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(9),
                ),
              ),
              onPressed: widget.viewModel.isDetectingLocation ? null : _locateMe,
              icon: widget.viewModel.isDetectingLocation
                  ? SizedBox(
                      width: 12,
                      height: 12,
                      child: CircularProgressIndicator(
                        strokeWidth: 1.6,
                        color: spec.accentColor,
                      ),
                    )
                  : const Icon(Icons.my_location_rounded, size: 14),
              label: Text(
                l10n.signalsDetectButton,
                style: const TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 8),

        // Interactive Map + Floating autocomplete overlay & zoom controls
        Expanded(
          child: ClipRRect(
            borderRadius: BorderRadius.circular(14),
            child: Stack(
              children: [
                FlutterMap(
                  mapController: _mapController,
                  options: MapOptions(
                    initialCenter: center,
                    initialZoom: hasPin ? 15.0 : 5.5,
                    onTap: _onMapTap,
                  ),
                  children: [
                    TileLayer(
                      urlTemplate:
                          'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
                      userAgentPackageName: 'dev.ratatosk.app',
                    ),
                    if (hasPin)
                      MarkerLayer(
                        markers: [
                          Marker(
                            point: center,
                            width: 44,
                            height: 44,
                            alignment: Alignment.topCenter,
                            child: Icon(
                              Icons.location_on_rounded,
                              size: 38,
                              color: spec.accentColor,
                              shadows: const [
                                Shadow(
                                  color: Colors.black54,
                                  blurRadius: 6,
                                  offset: Offset(0, 2),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                  ],
                ),

                // Bottom-left caption pill
                Positioned(
                  left: 8,
                  bottom: 8,
                  right: 48,
                  child: Align(
                    alignment: Alignment.bottomLeft,
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 9,
                        vertical: 4,
                      ),
                      decoration: BoxDecoration(
                        color: spec.surfaceColor.withValues(alpha: 0.9),
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(color: spec.borderColor),
                      ),
                      child: Text(
                        widget.viewModel.isCoarseNetworkLocation
                            ? l10n.signalsCoarseLocationHint
                            : (hasPin && cfg.displayLabel.isNotEmpty
                                ? '📍 ${cfg.displayLabel} (${cfg.latitude!.toStringAsFixed(5)}, ${cfg.longitude!.toStringAsFixed(5)})'
                                : l10n.signalsMapClickHint),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          color: spec.textColor,
                          fontSize: 10.5,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                  ),
                ),

                // Right zoom +/- buttons
                Positioned(
                  right: 8,
                  bottom: 8,
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      _MapZoomButton(
                        icon: Icons.add_rounded,
                        onTap: () => _mapController.move(
                          _mapController.camera.center,
                          (_mapController.camera.zoom + 1).clamp(2.0, 19.0),
                        ),
                      ),
                      const SizedBox(height: 4),
                      _MapZoomButton(
                        icon: Icons.remove_rounded,
                        onTap: () => _mapController.move(
                          _mapController.camera.center,
                          (_mapController.camera.zoom - 1).clamp(2.0, 19.0),
                        ),
                      ),
                    ],
                  ),
                ),

                // Autocomplete dropdown overlay
                if (_suggestions.isNotEmpty)
                  Positioned(
                    top: 6,
                    left: 6,
                    right: 6,
                    child: Material(
                      color: spec.surfaceColor.withValues(alpha: 0.97),
                      elevation: 6,
                      borderRadius: BorderRadius.circular(10),
                      child: Container(
                        decoration: BoxDecoration(
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(color: spec.borderColor),
                        ),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: _suggestions.map((s) {
                            return InkWell(
                              borderRadius: BorderRadius.circular(10),
                              onTap: () => _applySuggestion(s),
                              child: Padding(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 10,
                                  vertical: 6,
                                ),
                                child: Row(
                                  children: [
                                    Icon(
                                      Icons.place_outlined,
                                      size: 14,
                                      color: spec.accentColor,
                                    ),
                                    const SizedBox(width: 7),
                                    Expanded(
                                      child: Text(
                                        s.subtitle.isNotEmpty
                                            ? '${s.shortLabel} — ${s.subtitle}'
                                            : s.shortLabel,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          color: spec.textColor,
                                          fontSize: 11.5,
                                          fontWeight: FontWeight.w600,
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            );
                          }).toList(),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _MapZoomButton extends StatelessWidget {
  const _MapZoomButton({required this.icon, required this.onTap});

  final IconData icon;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    return Material(
      color: spec.surfaceColor.withValues(alpha: 0.92),
      borderRadius: BorderRadius.circular(8),
      child: InkWell(
        borderRadius: BorderRadius.circular(8),
        onTap: onTap,
        child: Container(
          width: 28,
          height: 28,
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: spec.borderColor),
          ),
          alignment: Alignment.center,
          child: Icon(icon, size: 16, color: spec.textColor),
        ),
      ),
    );
  }
}

// ==================== 5. LIVE LOCAL WEATHER PREVIEW ====================

class _WeatherDetailPanel extends StatefulWidget {
  const _WeatherDetailPanel({
    required this.viewModel,
    required this.onOpenMap,
  });

  final ChatViewModel viewModel;
  final VoidCallback onOpenMap;

  @override
  State<_WeatherDetailPanel> createState() => _WeatherDetailPanelState();
}

class _WeatherDetailPanelState extends State<_WeatherDetailPanel> {
  bool _loading = false;
  double? _temp;
  double? _feelsLike;
  double? _wind;
  int? _wmoCode;
  String? _loadedCoordKey;

  @override
  void initState() {
    super.initState();
    _maybeLoadWeather();
  }

  @override
  void didUpdateWidget(covariant _WeatherDetailPanel oldWidget) {
    super.didUpdateWidget(oldWidget);
    _maybeLoadWeather();
  }

  Future<void> _maybeLoadWeather({bool force = false}) async {
    final cfg = widget.viewModel.instantConfig;
    if (cfg.latitude == null || cfg.longitude == null) return;
    final key =
        '${cfg.latitude!.toStringAsFixed(2)},${cfg.longitude!.toStringAsFixed(2)}';
    if (!force && key == _loadedCoordKey) return;

    setState(() => _loading = true);
    try {
      final uri = Uri.https('api.open-meteo.com', '/v1/forecast', {
        'latitude': cfg.latitude!.toStringAsFixed(3),
        'longitude': cfg.longitude!.toStringAsFixed(3),
        'current':
            'temperature_2m,apparent_temperature,weather_code,wind_speed_10m',
      });
      final resp =
          await http.get(uri).timeout(const Duration(seconds: 4));
      if (resp.statusCode == 200 && mounted) {
        final cur = (jsonDecode(resp.body) as Map<String, dynamic>)['current']
            as Map<String, dynamic>?;
        setState(() {
          _temp = (cur?['temperature_2m'] as num?)?.toDouble();
          _feelsLike = (cur?['apparent_temperature'] as num?)?.toDouble();
          _wind = (cur?['wind_speed_10m'] as num?)?.toDouble();
          _wmoCode = (cur?['weather_code'] as num?)?.toInt();
          _loadedCoordKey = key;
        });
      }
    } catch (_) {
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  IconData _weatherIcon(int? code) {
    if (code == null || code <= 1) return Icons.wb_sunny_rounded;
    if (code <= 3) return Icons.cloud_queue_rounded;
    if (code <= 48) return Icons.foggy;
    if (code <= 67 || (code >= 80 && code <= 82)) return Icons.grain_rounded;
    if (code <= 77 || (code >= 85 && code <= 86)) return Icons.ac_unit_rounded;
    return Icons.thunderstorm_rounded;
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final cfg = widget.viewModel.instantConfig;
    final hasPin = cfg.latitude != null && cfg.longitude != null;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _StatusToggleHeader(
          icon: Icons.wb_sunny_outlined,
          title: l10n.signalsWeatherTitle,
          enabled: cfg.shareWeather,
          onToggle: () {
            final next = !cfg.shareWeather;
            widget.viewModel.updateInstantConfig(
              cfg.copyWith(
                shareWeather: next,
                shareLocation: next ? true : cfg.shareLocation,
              ),
            );
          },
        ),
        const SizedBox(height: 10),
        Expanded(
          child: Container(
            decoration: BoxDecoration(
              color: spec.backgroundColor.withValues(alpha: 0.48),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: spec.borderColor),
            ),
            alignment: Alignment.center,
            padding: const EdgeInsets.all(16),
            child: !hasPin
                ? Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        l10n.signalsWeatherNeedLocation,
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          color: spec.subtextColor,
                          fontSize: 12.5,
                        ),
                      ),
                      const SizedBox(height: 10),
                      OutlinedButton.icon(
                        onPressed: widget.onOpenMap,
                        icon: const Icon(Icons.map_outlined, size: 16),
                        label: Text(l10n.signalsOpenMapButton),
                      ),
                    ],
                  )
                : _loading
                    ? CircularProgressIndicator(color: spec.accentColor)
                    : Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Icon(
                                _weatherIcon(_wmoCode),
                                size: 42,
                                color: spec.accentColor,
                              ),
                              const SizedBox(width: 12),
                              Text(
                                _temp != null
                                    ? '${_temp!.toStringAsFixed(1)}°C'
                                    : '--°C',
                                style: TextStyle(
                                  color: spec.textColor,
                                  fontSize: 34,
                                  fontWeight: FontWeight.w800,
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 8),
                          Text(
                            cfg.displayLabel.isNotEmpty
                                ? cfg.displayLabel
                                : '${cfg.latitude!.toStringAsFixed(3)}, ${cfg.longitude!.toStringAsFixed(3)}',
                            style: TextStyle(
                              color: spec.textColor,
                              fontSize: 13,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          if (_feelsLike != null || _wind != null) ...[
                            const SizedBox(height: 4),
                            Text(
                              [
                                if (_feelsLike != null)
                                  'Ressenti ${_feelsLike!.toStringAsFixed(1)}°C',
                                if (_wind != null)
                                  'Vent ${_wind!.toStringAsFixed(1)} km/h',
                              ].join(' • '),
                              style: TextStyle(
                                color: spec.subtextColor,
                                fontSize: 11.5,
                              ),
                            ),
                          ],
                        ],
                      ),
          ),
        ),
      ],
    );
  }
}

// ==================== 6. LIVE CLIPBOARD VIEWER ====================

class _ClipboardDetailPanel extends StatefulWidget {
  const _ClipboardDetailPanel({required this.viewModel});

  final ChatViewModel viewModel;

  @override
  State<_ClipboardDetailPanel> createState() => _ClipboardDetailPanelState();
}

class _ClipboardDetailPanelState extends State<_ClipboardDetailPanel> {
  String _clipText = '';

  @override
  void initState() {
    super.initState();
    _readClipboard();
  }

  Future<void> _readClipboard() async {
    try {
      final data = await Clipboard.getData(Clipboard.kTextPlain);
      if (mounted) {
        setState(() => _clipText = data?.text ?? '');
      }
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final cfg = widget.viewModel.instantConfig;
    final trimmed = _clipText.trim();

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: _StatusToggleHeader(
                icon: Icons.content_paste_rounded,
                title: l10n.signalsClipboardTitle,
                enabled: cfg.shareClipboard,
                onToggle: () => widget.viewModel.updateInstantConfig(
                  cfg.copyWith(shareClipboard: !cfg.shareClipboard),
                ),
              ),
            ),
            const SizedBox(width: 8),
            TextButton.icon(
              style: TextButton.styleFrom(
                foregroundColor: spec.accentColor,
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
              ),
              onPressed: _readClipboard,
              icon: const Icon(Icons.refresh_rounded, size: 14),
              label: Text(
                l10n.signalsClipboardRefresh,
                style: const TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 8),
        Expanded(
          child: Container(
            decoration: BoxDecoration(
              color: spec.backgroundColor.withValues(alpha: 0.55),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: spec.borderColor),
            ),
            padding: const EdgeInsets.all(12),
            child: trimmed.isEmpty
                ? Center(
                    child: Text(
                      l10n.signalsClipboardEmpty,
                      style: TextStyle(
                        color: spec.subtextColor,
                        fontSize: 12,
                      ),
                    ),
                  )
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Expanded(
                        child: SingleChildScrollView(
                          child: SelectableText(
                            trimmed,
                            style: TextStyle(
                              color: spec.textColor,
                              fontSize: 12,
                              fontFamily: 'monospace',
                              height: 1.4,
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(height: 4),
                      Align(
                        alignment: Alignment.bottomRight,
                        child: Text(
                          '${trimmed.length} / 12 000',
                          style: TextStyle(
                            color: spec.subtextColor,
                            fontSize: 10.5,
                          ),
                        ),
                      ),
                    ],
                  ),
          ),
        ),
      ],
    );
  }
}

// ==================== 7. STAGED ATTACHMENTS GALLERY ====================

class _AttachmentsDetailPanel extends StatelessWidget {
  const _AttachmentsDetailPanel({
    required this.viewModel,
    this.onPickAttachment,
  });

  final ChatViewModel viewModel;
  final VoidCallback? onPickAttachment;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;
    final l10n = context.l10n;
    final attachments = viewModel.pendingAttachments;

    if (attachments.isEmpty) {
      return InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: onPickAttachment,
        child: Container(
          decoration: BoxDecoration(
            color: spec.backgroundColor.withValues(alpha: 0.36),
            borderRadius: BorderRadius.circular(14),
            border: Border.all(
              color: spec.borderColor.withValues(alpha: 0.65),
            ),
          ),
          alignment: Alignment.center,
          padding: const EdgeInsets.all(16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(
                Icons.add_photo_alternate_outlined,
                size: 28,
                color: spec.accentColor,
              ),
              const SizedBox(height: 8),
              Text(
                l10n.signalsStagingEmpty,
                textAlign: TextAlign.center,
                style: TextStyle(
                  color: spec.subtextColor,
                  fontSize: 12,
                ),
              ),
            ],
          ),
        ),
      );
    }

    return SingleChildScrollView(
      child: Wrap(
        spacing: 10,
        runSpacing: 10,
        children: [
          for (final att in attachments)
            _AttachmentThumbCard(attachment: att, viewModel: viewModel),
          if (onPickAttachment != null)
            InkWell(
              borderRadius: BorderRadius.circular(12),
              onTap: onPickAttachment,
              child: Container(
                width: 112,
                height: 112,
                decoration: BoxDecoration(
                  color: spec.backgroundColor.withValues(alpha: 0.45),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: spec.borderColor),
                ),
                alignment: Alignment.center,
                child: Icon(
                  Icons.add_rounded,
                  size: 26,
                  color: spec.accentColor,
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _AttachmentThumbCard extends StatelessWidget {
  const _AttachmentThumbCard({
    required this.attachment,
    required this.viewModel,
  });

  final AttachmentRef attachment;
  final ChatViewModel viewModel;

  @override
  Widget build(BuildContext context) {
    final spec = context.appTheme;

    return Container(
      width: 136,
      decoration: BoxDecoration(
        color: spec.backgroundColor.withValues(alpha: 0.72),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: spec.borderColor),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            height: 84,
            child: Stack(
              fit: StackFit.expand,
              children: [
                if (attachment.isImage && !viewModel.isOfflineDemo)
                  Image.network(
                    viewModel.buildAttachmentUrl(attachment.id, preview: true),
                    headers: {
                      'Authorization':
                          'Bearer ${viewModel.session.accessToken}',
                    },
                    fit: BoxFit.cover,
                    errorBuilder: (_, _, _) => Icon(
                      Icons.image_outlined,
                      color: spec.accentColor,
                    ),
                  )
                else
                  Center(
                    child: Icon(
                      Icons.insert_drive_file_outlined,
                      size: 28,
                      color: spec.accentColor,
                    ),
                  ),
                Positioned(
                  top: 4,
                  right: 4,
                  child: InkWell(
                    borderRadius: BorderRadius.circular(999),
                    onTap: () =>
                        viewModel.removePendingAttachment(attachment.id),
                    child: Container(
                      padding: const EdgeInsets.all(3),
                      decoration: BoxDecoration(
                        color: spec.surfaceColor.withValues(alpha: 0.88),
                        shape: BoxShape.circle,
                      ),
                      child: Icon(
                        Icons.close_rounded,
                        size: 13,
                        color: spec.textColor,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
            child: Text(
              attachment.filename,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                color: spec.textColor,
                fontSize: 11,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
