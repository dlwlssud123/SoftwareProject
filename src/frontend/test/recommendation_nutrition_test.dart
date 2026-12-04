import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:valueflow/models/recipe_record.dart';
import 'package:valueflow/models/recommendations.dart';
import 'package:valueflow/screens/recommendation_results.dart';
import 'package:valueflow/services/settings.dart';

void main() {
  testWidgets(
    'recommendation retains excluded ingredient notices without partial nutrient flags',
    (tester) async {
      tester.view.physicalSize = const Size(800, 3000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final computed = ComputedNutrition.fromJson({
        'servings': null,
        'total': {'energy_kcal': 480, 'protein_g': 20, 'sodium_mg': 10},
        'per_serving': null,
        'partial_nutrients': [],
        'complete': false,
        'density': <String, dynamic>{},
        'notices': [
          {
            'code': 'qualitative_not_counted',
            'label': '적당량으로 적힌 재료는 계산하지 않았어요.',
            'items': [
              {'name': '소금', 'amount_text': '적당량'},
            ],
          },
        ],
      });
      final recipe = Recipe(
        id: '9',
        name: '달걀볶음밥',
        ingredients: '쌀 100g, 소금 적당량',
        steps: const ['1. 익힌다'],
        calories: null,
        sodium: null,
        protein: null,
        carbs: null,
        fat: null,
        method: '볶기',
        allergens: const {},
        soft: false,
        fromServer: true,
        computed: computed,
      );
      await tester.pumpWidget(
        MaterialApp(
          home: RecipeDetail(recipe: recipe, settings: AppSettings()),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('적당량으로 적힌 재료는 계산하지 않았어요.'), findsOneWidget);
      expect(find.textContaining('소금 적당량'), findsWidgets);
      expect(cardNutrition(recipe), contains('(일부 재료)'));
    },
  );
}
