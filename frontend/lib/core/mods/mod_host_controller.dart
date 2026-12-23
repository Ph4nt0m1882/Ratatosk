import 'package:flutter/foundation.dart';

import '../network/ratatosk_api_client.dart';

/// UI slot contribution advertised by an active Ratatosk module (`/modules/contributions`).
class ModuleUiSlotContribution {
  const ModuleUiSlotContribution({
    required this.slot,
    required this.id,
    required this.title,
    required this.moduleId,
    required this.moduleInstanceId,
    required this.moduleName,
    required this.assetUrl,
    this.icon,
    this.description,
    this.renderer = 'webview',
  });

  final String slot;
  final String id;
  final String title;
  final String moduleId;
  final String moduleInstanceId;
  final String moduleName;
  final String assetUrl;
  final String? icon;
  final String? description;
  final String renderer;

  factory ModuleUiSlotContribution.fromJson(Map<String, dynamic> json) {
    return ModuleUiSlotContribution(
      slot: (json['slot'] ?? 'panel').toString(),
      id: (json['id'] ?? '').toString(),
      title: (json['title'] ?? json['id'] ?? 'Mod').toString(),
      moduleId: (json['module_id'] ?? '').toString(),
      moduleInstanceId: (json['module_instance_id'] ?? '').toString(),
      moduleName: (json['module_name'] ?? '').toString(),
      assetUrl: (json['asset_url'] ?? '').toString(),
      icon: json['icon']?.toString(),
      description: json['description']?.toString(),
      renderer: (json['renderer'] ?? 'webview').toString(),
    );
  }
}

/// Discovers and caches active module contributions (games, notebook_media, panels)
/// for Ratatosk's VS Code-style Flutter Mod Host (Level 2.5).
class ModHostController extends ChangeNotifier {
  ModHostController({required this.apiClient});

  final RatatoskApiClient apiClient;
  bool _loading = false;
  String? _error;
  List<ModuleUiSlotContribution> _uiSlots = const [];

  bool get loading => _loading;
  String? get error => _error;
  List<ModuleUiSlotContribution> get allUiSlots => _uiSlots;

  List<ModuleUiSlotContribution> slotsFor(String slot) =>
      _uiSlots.where((s) => s.slot == slot).toList();

  Future<void> refresh() async {
    _loading = true;
    _error = null;
    notifyListeners();
    try {
      final raw = await apiClient.getJson('/modules/contributions');
      if (raw is Map<String, dynamic> && raw['ui_slots'] is List) {
        _uiSlots = (raw['ui_slots'] as List)
            .whereType<Map<String, dynamic>>()
            .map(ModuleUiSlotContribution.fromJson)
            .toList();
      } else {
        _uiSlots = const [];
      }
    } catch (exc) {
      _error = exc.toString();
    } finally {
      _loading = false;
      notifyListeners();
    }
  }

  void clear() {
    _uiSlots = const [];
    _error = null;
    notifyListeners();
  }
}
