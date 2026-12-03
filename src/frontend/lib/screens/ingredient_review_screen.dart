import 'package:dio/dio.dart';
import 'package:flutter/material.dart';

import '../core/network/api_exception.dart';
import '../data/ai_api.dart';
import '../data/intake_api.dart';
import '../models/ai.dart';
import '../models/intake.dart';
import '../widgets/async_state_view.dart';
import '../widgets/common.dart';
import 'intake_screens.dart';

class IngredientReviewScreen extends StatefulWidget {
  const IngredientReviewScreen({
    required this.aiApi,
    required this.intakeApi,
    required this.name,
    required this.grams,
    super.key,
  });
  final AiApi aiApi;
  final IntakeApi intakeApi;
  final String name;
  final int grams;
  @override
  State<IngredientReviewScreen> createState() => _IngredientReviewScreenState();
}

class _IngredientReviewScreenState extends State<IngredientReviewScreen> {
  IngredientEstimate? _result;
  ApiException? _error;
  CancelToken? _request;
  bool _loading = true;
  List<FoodSelection?> _items = [];
  List<bool> _included = [];
  IntakePreview? _preview;
  String? _previewError;
  bool _calculating = false;
  int _previewGeneration = 0;

  List<FoodSelection> get _selected => [
    for (var i = 0; i < _items.length; i++)
      if (_included[i] && _items[i] != null) _items[i]!,
  ];

  List<ExcludedIngredient> get _excluded => [
    if (_result case final result?)
      for (var i = 0; i < result.ingredients.length; i++)
        if (!_included[i])
          ExcludedIngredient(
            widget.name,
            result.ingredients[i].name,
            result.ingredients[i].isWater
                ? 'water'
                : _items[i] == null
                ? 'unmatched'
                : 'user_excluded',
          ),
  ];

  Future<void> _refreshPreview() async {
    final generation = ++_previewGeneration;
    final selected = _selected;
    setState(() {
      _preview = null;
      _previewError = null;
      _calculating = selected.isNotEmpty;
    });
    if (selected.isEmpty) return;
    if (_included.asMap().entries.any(
      (e) => e.value && _items[e.key] == null,
    )) {
      setState(() {
        _calculating = false;
        _previewError = '선택한 재료 중 연결되지 않은 것이 있어요. 재료를 연결하거나 선택을 해제해 주세요.';
      });
      return;
    }
    try {
      final preview = await widget.intakeApi.preview(
        selected,
        analysisContext: AnalysisContext(_excluded),
      );
      if (mounted && generation == _previewGeneration) {
        setState(() => _preview = preview);
      }
    } on ApiException catch (error) {
      if (mounted && generation == _previewGeneration) {
        setState(() => _previewError = error.message);
      }
    } finally {
      if (mounted && generation == _previewGeneration) {
        setState(() => _calculating = false);
      }
    }
  }

  void _change(VoidCallback update) {
    setState(update);
    _refreshPreview();
  }

  FoodOrigin _origin(IngredientGuess row, IngredientEstimate result) =>
      FoodOrigin(
        method: 'ingredient_estimate',
        recognizedName: widget.name,
        ingredientName: row.name,
        referenceRecipeName: result.referenceName,
        quantityBasis: 'ai_estimate',
      );
  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (_request != null && _loading) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    final request = _request = CancelToken();
    try {
      final result = await widget.aiApi.ingredients(
        widget.name,
        widget.grams,
        request,
      );
      if (!mounted || request.isCancelled) return;
      setState(() {
        _result = result;
        _items = [
          for (final row in result.ingredients)
            row.matches
                .where((m) => !m.isSimilar)
                .firstOrNull
                ?.portion(1, origin: _origin(row, result)),
        ];
        _included = [
          for (var i = 0; i < result.ingredients.length; i++)
            !result.ingredients[i].isWater && _items[i] != null,
        ];
      });
      await _refreshPreview();
    } on ApiException catch (error) {
      if (mounted && !request.isCancelled) setState(() => _error = error);
    } finally {
      if (mounted && !request.isCancelled) setState(() => _loading = false);
    }
  }

  @override
  void dispose() {
    _request?.cancel();
    super.dispose();
  }

  Future<void> _find(int index) async {
    final food = await Navigator.of(context).push<FoodChoice>(
      MaterialPageRoute(
        builder: (_) => FoodSearchScreen(
          api: widget.intakeApi,
          initialQuery: _result!.ingredients[index].name,
        ),
      ),
    );
    if (food == null || !mounted) return;
    _change(() {
      _included[index] = true;
      _items[index] = FoodSelection(
        food,
        _result!.ingredients[index].grams,
        'g',
        estimated: true,
        origin: _origin(_result!.ingredients[index], _result!),
      );
    });
  }

  Future<void> _amount(int index) async {
    final item = _items[index]!;
    final changed = await showFoodPortionDialog(
      context,
      item.food,
      initial: item,
    );
    if (changed != null && mounted) _change(() => _items[index] = changed);
  }

  @override
  Widget build(BuildContext context) {
    final result = _result;
    final selected = _selected;
    final unresolved = _included.asMap().entries.any(
      (e) => e.value && _items[e.key] == null,
    );
    final omitted =
        result != null &&
        result.ingredients.asMap().entries.any(
          (e) => !_included[e.key] && !e.value.isWater,
        );
    return Scaffold(
      appBar: AppBar(title: const Text('예상 영양정보')),
      body: AsyncStateView(
        loading: _loading,
        isEmpty: result == null,
        error: _error,
        onRetry: _load,
        loadingMessage: '1인분의 예상 재료를 찾고 있어요',
        builder: (_) => ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Text(widget.name, style: Theme.of(context).textTheme.titleLarge),
            Notice(result!.notice),
            if (result.referenceName != null)
              Text(
                '공공 레시피 ${result.referenceName}의 재료 구성을 참고했어요. 분량은 AI가 1인분으로 예상했어요.',
              ),
            const SizedBox(height: 12),
            const Text(
              '예상 영양성분',
              style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold),
            ),
            if (_calculating) const LinearProgressIndicator(),
            if (omitted)
              const Notice(
                '영양정보를 찾지 못했거나 제외한 재료가 있어요. 아래 합계는 계산한 재료만 반영한 참고값이며 전체 요리의 영양보다 적을 수 있어요.',
              ),
            if (_preview case final preview?) ...[
              IntakeNutrientView(
                preview.total,
                key: const Key('ingredient-nutrition-summary'),
              ),
              for (final note in preview.notes) Text(note),
            ],
            if (_previewError != null) ...[
              Text(_previewError!),
              TextButton(
                onPressed: _refreshPreview,
                child: const Text('영양정보 다시 계산'),
              ),
            ],
            if (selected.isEmpty)
              const Notice(
                '영양정보를 찾은 재료가 없어 아직 계산할 수 없어요. 아래에서 재료를 찾아 연결해 주세요.',
              ),
            ExpansionTile(
              key: const Key('ingredient-edit-options'),
              title: const Text('재료와 양 수정 (선택)'),
              subtitle: const Text('실제 재료를 모르시면 예상값으로 계속할 수 있어요.'),
              children: [
                const Text('없는 재료는 체크를 빼고, 양이나 음식 종류가 다르면 바꿔 주세요.'),
                for (var i = 0; i < result.ingredients.length; i++)
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(12),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          CheckboxListTile(
                            contentPadding: EdgeInsets.zero,
                            title: Text(result.ingredients[i].name),
                            subtitle: Text(
                              'AI 예상 ${result.ingredients[i].grams} g',
                            ),
                            value: _included[i],
                            onChanged: result.ingredients[i].isWater
                                ? null
                                : (value) =>
                                      _change(() => _included[i] = value!),
                          ),
                          if (result.ingredients[i].isWater)
                            const Text('조리용 물은 영양 합산에서 제외해요.')
                          else ...[
                            if (_items[i] case final item?) ...[
                              Text('계산에 사용한 음식: ${item.food.name}'),
                              Text('계산할 양: ${item.amount} ${item.unit} · 예상값'),
                              TextButton(
                                onPressed: () => _amount(i),
                                child: const Text('양 바꾸기'),
                              ),
                            ] else ...[
                              const Text(
                                '이 재료에 맞는 음식을 골라 주세요. 찾지 못한 재료는 합계에 포함하지 않아요.',
                              ),
                              for (final match in result.ingredients[i].matches)
                                OutlinedButton(
                                  onPressed: () => _change(() {
                                    _included[i] = true;
                                    _items[i] = match.portion(
                                      1,
                                      origin: _origin(
                                        result.ingredients[i],
                                        result,
                                      ),
                                    );
                                  }),
                                  child: Text('${match.food.name} 선택 · 확인 필요'),
                                ),
                            ],
                            TextButton(
                              onPressed: () => _find(i),
                              child: const Text('재료 다시 찾기'),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
              ],
            ),
            if (unresolved)
              const Notice('체크한 재료를 모두 연결하거나, 계산에서 뺄 재료의 체크를 해제해 주세요.'),
            FilledButton(
              key: const Key('ingredients-confirm'),
              onPressed:
                  selected.isEmpty ||
                      unresolved ||
                      _calculating ||
                      _preview == null ||
                      _preview!.invalid.isNotEmpty
                  ? null
                  : () => Navigator.pop(
                      context,
                      IngredientReviewSelection(selected, _excluded),
                    ),
              child: Text(omitted ? '일부 재료의 참고값으로 계속' : '예상 영양정보로 계속'),
            ),
          ],
        ),
      ),
    );
  }
}
