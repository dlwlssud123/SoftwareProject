import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:valueflow/app.dart';
import 'package:valueflow/core/network/api_exception.dart';
import 'package:valueflow/data/demo_repository.dart';
import 'package:valueflow/data/recipe_api.dart';
import 'package:valueflow/data/recipe_library_api.dart';
import 'package:valueflow/models/recipe_record.dart';
import 'package:valueflow/screens/server_recipe_screens.dart';
import 'package:valueflow/services/settings.dart';

/// 서버 대신 정해 둔 레시피를 돌려준다. 처음 [failures]번은 서버 오류를 낸다.
class _FakeRecipeApi implements RecipeApi {
  _FakeRecipeApi(this.records, {this.failures = 0});

  final List<RecipeRecord> records;
  int failures;
  final offsets = <int>[];
  final requests = <Map<String, Object?>>[];

  @override
  Future<RecipePage> list({
    int limit = 20,
    int offset = 0,
    String? query,
    String? mealGroup,
    String? mealTime,
    Set<String> excludeAllergens = const {},
  }) async {
    offsets.add(offset);
    requests.add({
      'query': query,
      'group': mealGroup,
      'time': mealTime,
      'offset': offset,
    });
    if (failures > 0) {
      failures--;
      throw const ApiException(ApiErrorType.server, '서버에 문제가 생겼어요.');
    }
    final filtered = query == null || query.isEmpty
        ? records
        : records.where((r) => r.name.contains(query)).toList();
    return RecipePage(
      items: filtered.skip(offset).take(limit).toList(),
      limit: limit,
      offset: offset,
      total: filtered.length,
    );
  }

  @override
  Future<RecipeRecord> detail(String recipeId) async =>
      records.firstWhere((recipe) => recipe.recipeId == recipeId);
}

class _DeferredRecipeApi extends _FakeRecipeApi {
  _DeferredRecipeApi(super.records);
  final pending = <String, Completer<RecipePage>>{};
  @override
  Future<RecipePage> list({
    int limit = 20,
    int offset = 0,
    String? query,
    String? mealGroup,
    String? mealTime,
    Set<String> excludeAllergens = const {},
  }) {
    if (pending[query] case final request?) return request.future;
    return super.list(
      limit: limit,
      offset: offset,
      query: query,
      mealGroup: mealGroup,
      mealTime: mealTime,
      excludeAllergens: excludeAllergens,
    );
  }
}

class _ReadingSettings extends AppSettings {
  String? lastReading;

  @override
  Future<void> read(String text) async => lastReading = text;
}

/// 계약 표본(docs/설계/api_examples.json)의 레시피 상세를 바탕으로 만든다.
Map<String, dynamic> _sampleRecipe() {
  final file = File('../../docs/설계/api_examples.json');
  final json = jsonDecode(file.readAsStringSync()) as Map<String, dynamic>;
  final responses = json['responses'] as Map<String, dynamic>;
  return (responses['recipe_detail'] as Map<String, dynamic>)['data']
      as Map<String, dynamic>;
}

void main() {
  final sample = _sampleRecipe();

  RecipeRecord recipe(
    String id,
    String name, {
    Map<String, Object?> nutrition = const {},
    Map<String, Object?>? allergens,
    List<Map<String, Object?>>? ingredients,
    Map<String, Object?>? computed,
  }) {
    final json = jsonDecode(jsonEncode(sample)) as Map<String, dynamic>;
    json['recipe_id'] = id;
    json['name'] = name;
    // 테스트에서는 네트워크 이미지를 쓰지 않는다.
    json['images'] = {'small': null, 'large': null};
    (json['nutrition'] as Map<String, dynamic>).addAll(nutrition);
    if (allergens != null) json['allergens'] = allergens;
    if (ingredients != null) json['ingredients'] = ingredients;
    if (computed != null) json['computed_nutrition'] = computed;
    return RecipeRecord.fromJson(json);
  }

  Future<void> pump(WidgetTester tester, Widget home) async {
    tester.view.physicalSize = const Size(430, 932);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(MaterialApp(home: home));
    await tester.pumpAndSettle();
  }

  testWidgets('search and category retain meal context and reset pagination', (
    tester,
  ) async {
    final api = _FakeRecipeApi([recipe('1', '쌀죽'), recipe('2', '김치찌개')]);
    await pump(
      tester,
      ServerRecipeList(
        api: api,
        settings: AppSettings(),
        pickRecipe: true,
        mealSlot: MealSlot.breakfast,
      ),
    );
    expect(api.requests.single['time'], 'breakfast');
    await tester.enterText(find.byKey(const Key('recipe-search')), '쌀죽');
    await tester.tap(find.byTooltip('검색'));
    await tester.pumpAndSettle();
    expect(api.requests.last['query'], '쌀죽');
    expect(find.text('레시피 1개'), findsOneWidget);
    await tester.tap(find.byKey(const Key('recipe-group-rice')));
    await tester.pumpAndSettle();
    expect(api.requests.last, {
      'query': '쌀죽',
      'group': 'rice',
      'time': 'breakfast',
      'offset': 0,
    });
    expect(
      tester
          .widget<ChoiceChip>(find.byKey(const Key('recipe-group-rice')))
          .selected,
      isTrue,
    );
    await tester.enterText(find.byKey(const Key('recipe-search')), '없는요리');
    await tester.tap(find.byTooltip('검색'));
    await tester.pumpAndSettle();
    expect(find.textContaining('조건에 맞는 요리가 없어요'), findsOneWidget);
    expect(find.byKey(const Key('recipe-search')), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('late search responses cannot replace a newer result', (
    tester,
  ) async {
    final api = _DeferredRecipeApi([recipe('2', '새 검색 결과')]);
    final slow = Completer<RecipePage>();
    api.pending['느린 검색'] = slow;
    await pump(tester, ServerRecipeList(api: api, settings: AppSettings()));
    await tester.enterText(find.byKey(const Key('recipe-search')), '느린 검색');
    await tester.tap(find.byTooltip('검색'));
    await tester.pump();
    await tester.enterText(find.byKey(const Key('recipe-search')), '새 검색');
    await tester.tap(find.byTooltip('검색'));
    await tester.pumpAndSettle();
    expect(find.text('새 검색 결과'), findsOneWidget);
    slow.complete(
      RecipePage(
        items: [recipe('1', '오래된 결과')],
        total: 1,
        limit: 20,
        offset: 0,
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('오래된 결과'), findsNothing);
    expect(find.text('새 검색 결과'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('서버 레시피 목록에서 상세로 이동한다', (tester) async {
    final api = _FakeRecipeApi([recipe('108', '오렌지와 당근 만남주스')]);
    await pump(tester, ServerRecipeList(api: api, settings: AppSettings()));

    expect(find.text('레시피 1개'), findsOneWidget);
    expect(find.text('오렌지와 당근 만남주스'), findsOneWidget);

    await tester.tap(find.byKey(const Key('server-recipe-108')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('server-recipe-detail')), findsOneWidget);
    expect(find.text('60 kcal'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.byKey(const Key('server-recipe-step-1')),
      300,
    );
    expect(find.text('1. 오렌지는 깨끗이 씻어 껍질을 벗긴다.'), findsOneWidget);
  });

  testWidgets('없는 영양값과 알레르기 판정을 그대로 보여준다', (tester) async {
    final api = _FakeRecipeApi([
      recipe(
        '1',
        '달걀찜',
        nutrition: {'energy_kcal': null},
        allergens: {
          'basis': 'ingredient_name',
          'detected': [
            {'allergen': '알류', 'kind': 'direct', 'evidence': []},
          ],
          'needs_check': [
            {
              'ingredient': '소스',
              'term': '소스',
              'candidates': ['우유'],
            },
          ],
          'not_determinable': [],
          'complete': false,
        },
      ),
    ]);
    await pump(
      tester,
      ServerRecipeDetail(api: api, recipeId: '1', settings: AppSettings()),
    );

    expect(find.text('정보 없음'), findsOneWidget);
    expect(find.text('0 kcal'), findsNothing);
    expect(find.text('달걀 포함'), findsOneWidget);
    expect(find.text('우유 확인 필요'), findsOneWidget);
    expect(find.textContaining('재료 분석이 끝나지 않은'), findsOneWidget);
  });

  testWidgets('원문 재료명을 표시하고 읽으며 단계별 조리에 들어간다', (tester) async {
    final api = _FakeRecipeApi([
      recipe(
        '201',
        '민들레 샐러드',
        ingredients: [
          {
            'order_no': 1,
            'name': '오렌지',
            'name_raw': '오렌지(껍질)',
            'amount_text': '40g',
          },
        ],
      ),
    ]);
    final settings = _ReadingSettings();
    await pump(
      tester,
      ServerRecipeDetail(api: api, recipeId: '201', settings: settings),
    );

    final ingredient = find.text('오렌지(껍질)');
    await tester.scrollUntilVisible(ingredient, 220);
    expect(find.text('오렌지'), findsNothing);
    final read = find.byTooltip('재료 읽어주기');
    await tester.ensureVisible(read);
    await tester.tap(read);
    expect(settings.lastReading, '오렌지(껍질) 40g');

    final start = find.text('한 단계씩 따라 만들기');
    await tester.scrollUntilVisible(start, 260);
    await tester.tap(start);
    await tester.pumpAndSettle();
    expect(find.text('천천히 따라 만들어요'), findsOneWidget);
    expect(find.text('제공된 단계 1 / 6'), findsOneWidget);
    expect(find.text('1분 타이머 시작'), findsOneWidget);
  });

  testWidgets('목록을 못 불러오면 안내하고 다시 시도할 수 있다', (tester) async {
    final api = _FakeRecipeApi([recipe('108', '오렌지와 당근 만남주스')], failures: 1);
    await pump(tester, ServerRecipeList(api: api, settings: AppSettings()));

    expect(find.text('서버에 문제가 생겼어요.'), findsOneWidget);

    await tester.tap(find.text('다시 시도'));
    await tester.pumpAndSettle();

    expect(find.text('오렌지와 당근 만남주스'), findsOneWidget);
    expect(api.offsets, [0, 0]);
  });

  testWidgets('20개가 넘으면 다음 페이지를 이어서 불러온다', (tester) async {
    final api = _FakeRecipeApi([
      for (var i = 1; i <= 25; i++) recipe('$i', '레시피 $i'),
    ]);
    await pump(tester, ServerRecipeList(api: api, settings: AppSettings()));

    final more = find.byKey(const Key('server-recipe-more'));
    await tester.scrollUntilVisible(
      more,
      300,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.tap(more);
    await tester.pumpAndSettle();

    expect(api.offsets, [0, 20]);
    await tester.scrollUntilVisible(
      find.byKey(const Key('server-recipe-25')),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.byKey(const Key('server-recipe-more')), findsNothing);
  });

  testWidgets('서버가 연결되면 식단 화면에서 서버 레시피 목록을 연다', (tester) async {
    final api = _FakeRecipeApi([recipe('108', '오렌지와 당근 만남주스')]);
    await tester.pumpWidget(
      ValueFlowApp(
        repository: const DemoRepository([], []),
        settings: AppSettings(),
        recipeApi: api,
      ),
    );
    await tester.pumpAndSettle();

    final start = find.byKey(const Key('server-recipes-start'));
    await tester.scrollUntilVisible(start, 300);
    await tester.pumpAndSettle();
    expect(start.hitTestable(), findsOneWidget);
    await tester.tap(start);
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('server-recipe-list')), findsOneWidget);
  });

  Map<String, Object?> amounts(double kcal, double sodium) => {
    'energy_kcal': kcal,
    'carbohydrate_g': 36.5,
    'protein_g': 31.8,
    'fat_g': 39.0,
    'sodium_mg': sodium,
    'sugars_g': null,
    'fiber_g': null,
    'sat_fat_g': null,
    'cholesterol_mg': null,
    'potassium_mg': null,
    'calcium_mg': null,
  };

  Map<String, Object?> computedBlock({
    double? servings,
    List<Map<String, Object?>> notices = const [],
    List<String> partial = const [],
  }) => {
    'basis': 'whole_recipe',
    'servings': servings,
    'total': amounts(1244, 752.8),
    'per_serving': servings == null ? null : amounts(622, 376.4),
    'partial_nutrients': partial,
    'complete': notices.every((n) => n['code'] != 'partial'),
    'density': {
      'sodium_mg_per_1000kcal': 605.1,
      'carbohydrate_energy_pct': 23.5,
      'protein_energy_pct': 20.5,
      'fat_energy_pct': 56.5,
    },
    'notices': notices,
    'version': 'recipe-food-map-v8',
  };

  testWidgets('N인분이 있으면 재료로 계산한 1인분과 원문 표기를 구분해 보여준다', (tester) async {
    final api = _FakeRecipeApi([
      recipe(
        '3282',
        '어린잎채소 건두부말이',
        computed: computedBlock(
          servings: 2,
          notices: [
            {
              'code': 'estimated_amount',
              'label': '일부 재료는 양을 추정했어요',
              'items': [
                {'name': '건두부', 'amount_text': '(10장)', 'grams': 130.0},
              ],
            },
          ],
        ),
      ),
    ]);
    await pump(tester, ServerRecipeList(api: api, settings: AppSettings()));

    expect(find.textContaining('1인분 622 kcal'), findsOneWidget);

    await tester.tap(find.byKey(const Key('server-recipe-3282')));
    await tester.pumpAndSettle();

    expect(find.text('재료로 계산한 1인분 (2인분 기준)'), findsOneWidget);
    expect(find.text('622 kcal'), findsOneWidget);
    expect(find.text('376 mg'), findsOneWidget);
    expect(find.text('일부 재료는 양을 추정했어요\n건두부 (10장)'), findsOneWidget);
    // 원문 1인분 값(60 kcal)은 큰 숫자 칸이 아니라 '원문 표기' 줄에만 나온다.
    expect(find.text('60 kcal'), findsNothing);
    expect(
      find.textContaining('원문 표기(1인분 기준 미확인): 열량 60 kcal'),
      findsOneWidget,
    );
  });

  testWidgets('N인분이 없으면 레시피 전체 합계로 보여주고 1인분을 만들지 않는다', (tester) async {
    final api = _FakeRecipeApi([
      recipe(
        '1',
        '두부조림',
        computed: computedBlock(
          partial: ['sodium_mg'],
          notices: [
            {'code': 'partial', 'label': '일부 재료만 계산한 값이에요', 'items': []},
          ],
        ),
      ),
    ]);
    await pump(tester, ServerRecipeList(api: api, settings: AppSettings()));

    expect(find.textContaining('전체 1244 kcal'), findsOneWidget);

    await tester.tap(find.byKey(const Key('server-recipe-1')));
    await tester.pumpAndSettle();

    expect(find.text('레시피 전체 (재료 기준)'), findsOneWidget);
    expect(find.textContaining('1인분 ('), findsNothing);
    expect(find.text('1244 kcal'), findsOneWidget);
    expect(find.text('753 mg (일부 재료)'), findsOneWidget);
    expect(find.text('일부 재료만 계산한 값이에요'), findsOneWidget);
  });

  testWidgets('계산 전인 레시피는 원문 표기로 보여준다', (tester) async {
    final api = _FakeRecipeApi([recipe('108', '오렌지와 당근 만남주스')]);
    await pump(
      tester,
      ServerRecipeDetail(api: api, recipeId: '108', settings: AppSettings()),
    );

    expect(
      find.byKey(const Key('server-recipe-computed-nutrition')),
      findsNothing,
    );
    expect(find.text('원문 표기'), findsOneWidget);
    expect(find.text('60 kcal'), findsOneWidget);
  });
}
