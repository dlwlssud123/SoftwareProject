import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'account.dart';
import 'settings.dart';

/// A local acknowledgement only: no food, health data or rewards are stored.
class MealFeedback extends ChangeNotifier {
  MealFeedback(
    this.account,
    this.settings,
    this.storage, {
    required String serverOrigin,
  }) : _scope = 'meal-feedback-v1:$serverOrigin',
       _owner = account.session?.userId {
    account.addListener(_changed);
    settings.addListener(_changed);
  }

  final Account account;
  final AppSettings settings;
  final FlutterSecureStorage storage;
  final String _scope;
  String? _owner;
  String? _mealId;
  bool _disposed = false;
  int _generation = 0;
  Future<void> _tail = Future.value();
  final _consumed = <String>{};
  final _cancelled = <String>{};
  static const _timeout = Duration(seconds: 2);

  String? get mealId =>
      settings.characterFeedback && account.session?.userId == _owner
      ? _mealId
      : null;

  void _changed() {
    if (_owner != account.session?.userId) {
      _owner = account.session?.userId;
      _generation++;
      _mealId = null;
    }
    if (!settings.characterFeedback) {
      _generation++;
      _mealId = null;
    }
    notifyListeners();
  }

  void dismiss() {
    if (_disposed) return;
    _mealId = null;
    notifyListeners();
  }

  Future<void> confirmed(String owner, String id) {
    final generation = _generation;
    final enabled = settings.characterFeedback;
    return _enqueue(() async {
      if (_disposed ||
          account.session?.userId != owner ||
          generation != _generation) {
        return;
      }
      final key = '$_scope:$owner:$id';
      if (_consumed.contains(key)) return;
      final previous = await storage.read(key: key).timeout(_timeout);
      if (_cancelled.contains(key)) return;
      if (previous != null) {
        _consumed.add(key);
        return;
      }
      await storage.write(key: key, value: 'confirmed').timeout(_timeout);
      _consumed.add(key);
      if (!_disposed &&
          !_cancelled.contains(key) &&
          enabled &&
          settings.characterFeedback &&
          generation == _generation &&
          account.session?.userId == owner) {
        _mealId = id;
        notifyListeners();
      }
    });
  }

  Future<void> revoked(String owner, String id) {
    final key = '$_scope:$owner:$id';
    _consumed.add(key);
    _cancelled.add(key);
    if (_owner == owner && _mealId == id) dismiss();
    return _enqueue(
      () => storage.write(key: key, value: 'cancelled').timeout(_timeout),
    );
  }

  Future<void> _enqueue(Future<void> Function() action) {
    return _tail = _tail.then((_) async {
      try {
        await action();
      } catch (_) {
        // Optional feedback must never turn a confirmed server save into a failure.
      }
    });
  }

  @override
  void dispose() {
    _disposed = true;
    account.removeListener(_changed);
    settings.removeListener(_changed);
    super.dispose();
  }
}
