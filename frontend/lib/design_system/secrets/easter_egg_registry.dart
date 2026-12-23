import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Descriptor for a hidden Easter Egg (Level 3.5).
class EasterEggSpec {
  const EasterEggSpec({
    required this.id,
    required this.title,
    required this.message,
  });

  final String id;
  final String title;
  final String message;
}

/// Ultra-lightweight registry tracking hidden delights with zero runtime overhead.
class EasterEggRegistry extends ChangeNotifier {
  EasterEggRegistry({List<EasterEggSpec> eggs = const []}) {
    for (final egg in eggs) {
      _eggs[egg.id] = egg;
    }
  }

  static const _storageKey = 'ds_discovered_eggs_v1';

  final Map<String, EasterEggSpec> _eggs = {};
  final Set<String> _discovered = {};
  EasterEggSpec? _lastTriggered;

  int get totalCount => _eggs.length;
  int get discoveredCount => _discovered.length;
  Set<String> get discoveredIds => Set.unmodifiable(_discovered);
  EasterEggSpec? get lastTriggered => _lastTriggered;

  void register(EasterEggSpec egg) {
    _eggs[egg.id] = egg;
  }

  Future<void> initialize() async {
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getStringList(_storageKey);
    if (saved != null) {
      _discovered
        ..clear()
        ..addAll(saved.where(_eggs.containsKey));
      notifyListeners();
    }
  }

  /// Trigger an Easter Egg by [id]. Returns the spec if known.
  Future<EasterEggSpec?> trigger(String id) async {
    final egg = _eggs[id];
    if (egg == null) return null;
    final newlyFound = _discovered.add(id);
    _lastTriggered = egg;
    notifyListeners();
    if (newlyFound) {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setStringList(_storageKey, _discovered.toList());
    }
    return egg;
  }

  void dismissBanner() {
    if (_lastTriggered == null) return;
    _lastTriggered = null;
    notifyListeners();
  }
}
