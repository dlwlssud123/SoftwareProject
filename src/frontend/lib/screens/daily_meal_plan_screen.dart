import 'package:flutter/material.dart';

import '../core/network/api_exception.dart';
import '../data/meal_recommendation_api.dart';
import '../data/recipe_api.dart';
import '../data/recipe_library_api.dart';
import '../models/recommendations.dart';
import '../services/settings.dart';
import '../widgets/common.dart';
import 'server_recipe_screens.dart';

const dailySlots = [MealSlot.breakfast, MealSlot.lunch, MealSlot.dinner];

class DailyMealPlanScreen extends StatefulWidget {
  const DailyMealPlanScreen({
    required this.date,
    required this.previous,
    required this.profile,
    required this.recommendations,
    required this.library,
    required this.recipes,
    required this.settings,
    super.key,
  });

  final DateTime date;
  final Map<MealSlot, PlanEntry> previous;
  final UserProfile profile;
  final MealRecommendationApi recommendations;
  final RecipeLibraryApi library;
  final RecipeApi recipes;
  final AppSettings settings;

  @override
  State<DailyMealPlanScreen> createState() => _DailyMealPlanScreenState();
}

class _DailyMealPlanScreenState extends State<DailyMealPlanScreen> {
  late Map<MealSlot, PlanEntry> _previous = Map.of(widget.previous);
  final _choices = <MealSlot, RecipeMatch>{};
  final _candidates = <MealSlot, List<RecipeMatch>>{};
  final _skipped = <MealSlot>{};
  final _warnings = <String>{};
  bool _busy = true, _needsCheck = false, _allowPop = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _recommend();
  }

  RecipeMatch? _alternative(MealSlot slot, List<RecipeMatch> candidates) {
    final used = _choices.entries
        .where((entry) => entry.key != slot && !_skipped.contains(entry.key))
        .map((entry) => entry.value.recipe);
    final current = _choices[slot]?.recipe;
    for (final candidate in candidates) {
      final recipe = candidate.recipe;
      if (recipe.revisionId == null || recipe.id == current?.id) continue;
      if (used.any(
        (other) =>
            other.id == recipe.id || other.name.trim() == recipe.name.trim(),
      )) {
        continue;
      }
      return candidate;
    }
    return null;
  }

  Future<void> _recommend({MealSlot? only}) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final slots = only == null ? dailySlots : [only];
      final results = await Future.wait([
        for (final slot in slots)
          widget.recommendations.recommend(
            widget.profile,
            MealTime.values.byName(slot.name),
            limit: 20,
          ),
      ]);
      if (!mounted) return;
      setState(() {
        if (only == null) {
          _choices.clear();
          _skipped.clear();
          _warnings.clear();
        }
        for (var index = 0; index < slots.length; index++) {
          final slot = slots[index];
          final result = results[index];
          _candidates[slot] = result.items;
          _warnings.addAll(result.warnings);
          final next = _alternative(slot, result.items);
          if (next != null) {
            _choices[slot] = next;
            _skipped.remove(slot);
          } else {
            _error =
                '${slot.label}에 조건이 맞는 다른 메뉴가 없어요. 후보를 직접 고르거나 계획에서 빼 주세요.';
          }
        }
      });
    } on ApiException catch (error) {
      if (mounted) setState(() => _error = error.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pick(MealSlot slot) async {
    final choices = _candidates[slot] ?? [];
    final picked = await showDialog<RecipeMatch>(
      context: context,
      builder: (context) => SimpleDialog(
        title: Text('${slot.label} 추천 후보에서 고르기'),
        children: [
          if (choices.isEmpty)
            const Padding(
              padding: EdgeInsets.all(20),
              child: Text('추천 후보가 없어요. 다시 추천받아 주세요.'),
            ),
          for (final choice in choices)
            SimpleDialogOption(
              onPressed: () => Navigator.of(context).pop(choice),
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text(choice.recipe.name),
              ),
            ),
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: const Text('취소'),
          ),
        ],
      ),
    );
    if (picked == null || !mounted) return;
    setState(() {
      _choices[slot] = picked;
      _skipped.remove(slot);
    });
  }

  Map<MealSlot, RecipeChoice> get _selected => {
    for (final entry in _choices.entries)
      if (!_skipped.contains(entry.key))
        entry.key: RecipeChoice(
          entry.value.recipe.id,
          entry.value.recipe.name,
          revisionId: entry.value.recipe.revisionId,
        ),
  };

  Future<void> _finish() async {
    setState(() => _allowPop = true);
    await WidgetsBinding.instance.endOfFrame;
    if (mounted) Navigator.of(context).pop(true);
  }

  Future<void> _checkSaved() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final saved = await widget.library.plan(widget.date);
      if (!mounted) return;
      final selected = _selected;
      final actual = {
        for (final entry in saved.entries)
          if (dailySlots.contains(entry.key)) entry.key: entry.value,
      };
      if (selected.length == actual.length &&
          selected.entries.every(
            (entry) =>
                actual[entry.key]?.recipe.revisionId == entry.value.revisionId,
          )) {
        await _finish();
        return;
      }
      setState(() {
        _previous = saved;
        _needsCheck = false;
        _error = '현재 저장된 식단을 확인했어요. 추천안을 검토하고 저장해 주세요.';
      });
    } on ApiException catch (error) {
      if (mounted) setState(() => _error = error.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _save() async {
    if (_busy || _needsCheck) return;
    if (_previous.keys.any(dailySlots.contains)) {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('저장된 하루 식단을 바꿀까요?'),
          scrollable: true,
          content: Text(
            [
              '아래 식단이 지금 보고 있는 추천안으로 바뀝니다. 간식과 특별 메뉴는 유지해요.',
              for (final slot in dailySlots)
                if (_previous[slot] case final entry?)
                  '${slot.label}: ${entry.recipe.name}',
            ].join('\n'),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(context).pop(false),
              child: const Text('취소'),
            ),
            FilledButton(
              onPressed: () => Navigator.of(context).pop(true),
              child: const Text('바꾸고 저장'),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.library.putDay(widget.date, _selected, previous: _previous);
      if (mounted) await _finish();
    } on ApiException catch (error) {
      if (mounted) {
        setState(() {
          _needsCheck = true;
          _error = '${error.message}\n추천안은 보관했어요. 저장된 식단을 확인한 뒤 진행해 주세요.';
        });
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _back(bool didPop) async {
    if (didPop || _busy) return;
    final discard = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('추천안을 닫을까요?'),
        content: Text(
          _needsCheck
              ? '저장 여부를 아직 확인하지 못했어요. 내 식단에서 확인할 수 있어요.'
              : '저장하지 않은 추천안은 사라져요. 기존 식단은 바뀌지 않아요.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('계속 보기'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('닫기'),
          ),
        ],
      ),
    );
    if (discard != true || !mounted) return;
    setState(() => _allowPop = true);
    await WidgetsBinding.instance.endOfFrame;
    if (mounted) Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) => PopScope<bool>(
    canPop: _allowPop,
    onPopInvokedWithResult: (didPop, _) => _back(didPop),
    child: Scaffold(
      appBar: AppBar(title: const Text('하루 식단 추천')),
      body: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          Text(
            MaterialLocalizations.of(context).formatFullDate(widget.date),
            style: Theme.of(context).textTheme.titleLarge,
          ),
          const Notice(
            '끼니마다 대표 메뉴 하나를 고르는 계획이에요. 영양적으로 완성된 하루 식단을 뜻하지 않아요. 저장 전까지 기존 식단은 바뀌지 않아요.',
          ),
          if (widget.profile.allergies.isNotEmpty)
            Text('제외할 알레르기: ${widget.profile.allergies.join(', ')}'),
          if (_busy) const LinearProgressIndicator(),
          if (_error != null)
            Semantics(liveRegion: true, child: Notice(_error!)),
          if (_needsCheck)
            FilledButton(
              key: const Key('daily-plan-check'),
              onPressed: _busy ? null : _checkSaved,
              child: const Text('저장된 식단 확인'),
            ),
          for (final warning in _warnings) Notice(warning),
          for (final slot in dailySlots) ...[
            SectionTitle(slot.label),
            if (_skipped.contains(slot))
              const Text('이 끼니는 계획에서 뺐어요.')
            else if (_choices[slot] case final choice?) ...[
              Text(
                choice.recipe.name,
                key: Key('daily-plan-${slot.name}-name'),
                style: Theme.of(context).textTheme.titleLarge,
              ),
              for (final reason in choice.reasons) Text(reason),
              TextButton(
                onPressed: _busy
                    ? null
                    : () => Navigator.of(context).push(
                        MaterialPageRoute<void>(
                          builder: (_) => ServerRecipeDetail(
                            api: widget.recipes,
                            recipeId: choice.recipe.id,
                            settings: widget.settings,
                          ),
                        ),
                      ),
                child: const Text('레시피 보기'),
              ),
            ] else
              const Text('추천 메뉴가 없어요. 다시 추천받거나 이 끼니를 계획에서 빼 주세요.'),
            Wrap(
              spacing: 8,
              children: [
                OutlinedButton(
                  key: Key('daily-plan-${slot.name}-replace'),
                  onPressed: _busy ? null : () => _recommend(only: slot),
                  child: const Text('다른 메뉴'),
                ),
                OutlinedButton(
                  key: Key('daily-plan-${slot.name}-pick'),
                  onPressed: _busy ? null : () => _pick(slot),
                  child: const Text('직접 고르기'),
                ),
                TextButton(
                  key: Key('daily-plan-${slot.name}-skip'),
                  onPressed: _busy
                      ? null
                      : () => setState(() {
                          _skipped.add(slot);
                        }),
                  child: const Text('계획에서 빼기'),
                ),
              ],
            ),
          ],
          const SizedBox(height: 20),
          OutlinedButton(
            onPressed: _busy || _needsCheck ? null : () => _recommend(),
            child: const Text('하루 메뉴 다시 추천'),
          ),
          FilledButton(
            key: const Key('daily-plan-save'),
            onPressed:
                _busy ||
                    _needsCheck ||
                    dailySlots.any(
                      (slot) =>
                          !_skipped.contains(slot) &&
                          !_choices.containsKey(slot),
                    )
                ? null
                : _save,
            child: const Text('이 식단으로 저장'),
          ),
        ],
      ),
    ),
  );
}
