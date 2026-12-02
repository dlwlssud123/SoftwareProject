import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:valueflow/core/network/api_client.dart';
import 'package:valueflow/data/guest_session.dart';
import 'package:valueflow/data/meal_recommendation_api.dart';
import 'package:valueflow/data/recipe_api.dart';
import 'package:valueflow/data/recipe_library_api.dart';
import 'package:valueflow/models/recommendations.dart';
import 'package:valueflow/screens/daily_meal_plan_screen.dart';
import 'package:valueflow/services/settings.dart';

String revision(int id) =>
    '00000000-0000-4000-8000-${id.toString().padLeft(12, '0')}';

class _Server {
  _Server() {
    final client = ApiClient(dio: dio);
    final session = GuestSession(client);
    library = RecipeLibraryApi(client, session);
    recommendations = MealRecommendationApi(client, session: session);
    recipes = RecipeApi(client);
    dio.interceptors.add(
      InterceptorsWrapper(
        onRequest: (request, handler) {
          requests.add(request);
          Object? data;
          if (request.path.endsWith('/auth/guest')) {
            data = {'access_token': List.filled(43, 'a').join()};
          } else if (request.path.endsWith('/meal/recommendations')) {
            data = {
              'items': [
                for (var id = 1; id <= candidateCount; id++)
                  {
                    'item': {
                      'recipe_id': '$id',
                      'name': '메뉴 $id',
                      'ingredients_text': '쌀 100g',
                      'steps': [
                        {'no': 1, 'text': '끓인다'},
                      ],
                      'nutrition': <String, dynamic>{},
                      'allergens': {'detected': []},
                      'images': {'small': null},
                      'source': {'revision_id': revision(id)},
                    },
                    'reasons': ['선택한 조건으로 골랐어요.'],
                  },
              ],
              'warnings': [],
            };
          } else if (request.path.contains('/meal-plans/')) {
            if (request.method == 'PUT') {
              if (saveError) {
                handler.reject(
                  DioException(
                    requestOptions: request,
                    type: DioExceptionType.connectionError,
                  ),
                );
                return;
              }
              saved = [
                for (final item in request.data['items'])
                  {
                    ...item as Map<String, dynamic>,
                    'name': '저장 메뉴',
                    'is_active': true,
                  },
              ];
            }
            data = {'plan_date': request.path.split('/').last, 'items': saved};
          } else {
            throw StateError('Unexpected request ${request.path}');
          }
          handler.resolve(
            Response(
              requestOptions: request,
              statusCode: 200,
              data: {'data': data},
            ),
          );
        },
      ),
    );
  }
  final dio = Dio(BaseOptions(baseUrl: 'https://example.test'));
  final requests = <RequestOptions>[];
  late final RecipeLibraryApi library;
  late final MealRecommendationApi recommendations;
  late final RecipeApi recipes;
  List<Map<String, dynamic>> saved = [];
  bool saveError = false;
  int candidateCount = 4;
}

Future<void> _open(
  WidgetTester tester,
  _Server server, {
  Map<MealSlot, PlanEntry> previous = const {},
  Size size = const Size(800, 1600),
  double textScale = 1,
}) async {
  await tester.binding.setSurfaceSize(size);
  addTearDown(() => tester.binding.setSurfaceSize(null));
  await tester.pumpWidget(
    MaterialApp(
      builder: (context, child) => MediaQuery.withClampedTextScaling(
        minScaleFactor: textScale,
        child: child!,
      ),
      home: Builder(
        builder: (context) => Scaffold(
          body: TextButton(
            child: const Text('open'),
            onPressed: () => Navigator.of(context).push<bool>(
              MaterialPageRoute(
                builder: (_) => DailyMealPlanScreen(
                  date: DateTime(2026, 12, 2),
                  previous: previous,
                  profile: const UserProfile(
                    name: '',
                    age: 0,
                    gender: '',
                    region: '',
                    district: '',
                    allergies: {'달걀'},
                    conditions: {'고혈압'},
                    preferredIngredients: {'두부'},
                    simpleCooking: true,
                  ),
                  recommendations: server.recommendations,
                  library: server.library,
                  recipes: server.recipes,
                  settings: AppSettings(voice: false),
                ),
              ),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
}

void main() {
  setUp(() => FlutterSecureStorage.setMockInitialValues({}));

  testWidgets(
    'three previews are distinct, swapping lunch keeps other meals and conditions, then saves once',
    (tester) async {
      final server = _Server();
      await _open(tester, server);
      expect(find.text('메뉴 1'), findsOneWidget);
      expect(find.text('메뉴 2'), findsOneWidget);
      expect(find.text('메뉴 3'), findsOneWidget);
      expect(server.requests.where((r) => r.method == 'PUT'), isEmpty);
      await tester.tap(find.byKey(const Key('daily-plan-lunch-replace')));
      await tester.pumpAndSettle();
      expect(find.text('메뉴 1'), findsOneWidget);
      expect(find.text('메뉴 4'), findsOneWidget);
      expect(find.text('메뉴 3'), findsOneWidget);
      for (final request in server.requests.where(
        (r) => r.path.endsWith('/meal/recommendations'),
      )) {
        expect(request.data['exclude_allergens'], ['알류']);
        expect(request.data['health_conditions'], ['hypertension']);
        expect(request.data['preferred_ingredients'], ['두부']);
        expect(request.data['simple_cooking'], true);
        expect(request.data['limit'], 20);
      }
      await tester.ensureVisible(find.byKey(const Key('daily-plan-save')));
      await tester.tap(find.byKey(const Key('daily-plan-save')));
      await tester.pumpAndSettle();
      final saves = server.requests.where((r) => r.method == 'PUT').toList();
      expect(saves, hasLength(1));
      expect(saves.single.path, '/api/v1/meal-plans/2026-12-02');
      expect(
        [for (final item in saves.single.data['items']) item['recipe_id']],
        ['1', '4', '3'],
      );
      expect(saves.single.data['expected_items'], isEmpty);
      expect(find.text('open'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'manual choice and omitted meal remain a preview and overwrite can be cancelled',
    (tester) async {
      final server = _Server();
      await _open(
        tester,
        server,
        previous: {
          MealSlot.lunch: PlanEntry(
            RecipeChoice('8', '기존 점심', revisionId: revision(8)),
            isActive: true,
          ),
        },
      );
      await tester.tap(find.byKey(const Key('daily-plan-breakfast-pick')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('메뉴 4'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('daily-plan-dinner-skip')));
      await tester.pumpAndSettle();
      expect(find.text('이 끼니는 계획에서 뺐어요.'), findsOneWidget);
      await tester.ensureVisible(find.byKey(const Key('daily-plan-save')));
      await tester.tap(find.byKey(const Key('daily-plan-save')));
      await tester.pumpAndSettle();
      expect(find.textContaining('기존 점심'), findsOneWidget);
      await tester.tap(find.text('취소'));
      await tester.pumpAndSettle();
      expect(server.requests.where((r) => r.method == 'PUT'), isEmpty);
      await tester.tap(find.byKey(const Key('daily-plan-save')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('바꾸고 저장'));
      await tester.pumpAndSettle();
      final save = server.requests.singleWhere((r) => r.method == 'PUT');
      expect(
        [for (final item in save.data['items']) item['meal_slot']],
        ['breakfast', 'lunch'],
      );
      expect(save.data['expected_items'], [
        {'meal_slot': 'lunch', 'recipe_revision_id': revision(8)},
      ]);
    },
  );

  testWidgets(
    'lost save response preserves preview and requires checking before a second save',
    (tester) async {
      final server = _Server()..saveError = true;
      await _open(tester, server);
      await tester.ensureVisible(find.byKey(const Key('daily-plan-save')));
      await tester.tap(find.byKey(const Key('daily-plan-save')));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('daily-plan-save')))
            .onPressed,
        isNull,
      );
      expect(find.text('메뉴 1'), findsOneWidget);
      server.saveError = false;
      await tester.ensureVisible(find.byKey(const Key('daily-plan-check')));
      await tester.tap(find.byKey(const Key('daily-plan-check')));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('daily-plan-save')))
            .onPressed,
        isNotNull,
      );
      expect(server.requests.where((r) => r.method == 'PUT'), hasLength(1));
    },
  );

  testWidgets('a skipped meals recipe becomes available for another meal', (
    tester,
  ) async {
    final server = _Server()..candidateCount = 3;
    await _open(tester, server);
    await tester.tap(find.byKey(const Key('daily-plan-breakfast-skip')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('daily-plan-lunch-replace')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('daily-plan-breakfast-name')), findsNothing);
    expect(
      tester.widget<Text>(find.byKey(const Key('daily-plan-lunch-name'))).data,
      '메뉴 1',
    );
    expect(
      tester.widget<Text>(find.byKey(const Key('daily-plan-dinner-name'))).data,
      '메뉴 3',
    );
  });

  testWidgets(
    'daily plan can be reviewed and saved on a narrow screen with large text',
    (tester) async {
      final server = _Server();
      await _open(tester, server, size: const Size(360, 800), textScale: 1.4);
      await tester.scrollUntilVisible(
        find.byKey(const Key('daily-plan-save')),
        300,
      );
      await tester.tap(find.byKey(const Key('daily-plan-save')));
      await tester.pumpAndSettle();
      expect(server.requests.where((r) => r.method == 'PUT'), hasLength(1));
      expect(tester.takeException(), isNull);
    },
  );
}
