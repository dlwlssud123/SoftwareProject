import 'dart:async';
import 'package:flutter/material.dart';
import '../data/demo_repository.dart';
import '../data/recipe_library_api.dart';
import '../widgets/recipe_actions.dart';
import '../widgets/ingredient_shopping_button.dart';
import '../models/recipe_record.dart' show ComputedNutrition;
import '../models/recommendations.dart';
import '../models/share_content.dart';
import 'share_preview_screen.dart';
import '../models/recipe_ingredients.dart';
import '../services/settings.dart';
import '../theme.dart';
import '../widgets/common.dart';

const _allergyNotice =
    '알레르기 제외는 레시피에 적힌 재료를 기준으로 해요. 조리 전에 실제 재료와 제품 표시를 확인해 주세요.';

class RecommendationResults extends StatelessWidget {
  const RecommendationResults({
    required this.repository,
    required this.settings,
    required this.profile,
    required this.time,
    this.welfare = false,
    this.serverMeals,
    this.library,
    super.key,
  });
  final DemoRepository repository;
  final AppSettings settings;
  final UserProfile profile;
  final MealTime time;
  final bool welfare;
  final MealRecommendations? serverMeals;
  final RecipeLibraryApi? library;

  @override
  Widget build(BuildContext context) {
    final meals = welfare
        ? <RecipeMatch>[]
        : serverMeals?.items ?? repository.recommendMeals(profile, time);
    final services = welfare
        ? repository.recommendWelfare(profile)
        : <WelfareMatch>[];
    final count = welfare ? services.length : meals.length;
    final hasAllergyFilter = !welfare && profile.allergies.isNotEmpty;
    final hasCookingPreference =
        (profile.softFood || profile.simpleCooking) &&
        meals.any(
          (match) => match.softMatch != null || match.simpleMatch != null,
        );
    final preferredMeals = hasCookingPreference
        ? meals
              .where(
                (match) => match.softMatch == true || match.simpleMatch == true,
              )
              .toList()
        : const <RecipeMatch>[];
    final otherMeals = hasCookingPreference
        ? meals.where(
            (match) => match.softMatch != true && match.simpleMatch != true,
          )
        : meals;
    return Scaffold(
      key: Key(welfare ? 'welfare-results' : 'recipe-results'),
      appBar: AppBar(title: Text(welfare ? '복지 추천 결과' : '식단 추천 결과')),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(22, 10, 22, 28),
        children: [
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Tag(welfare ? '맞춤 복지 · 공공데이터' : '맞춤 식단 · 공공데이터'),
              IconButton(
                tooltip: '추천 안내 읽어주기',
                onPressed: () => readAloud(
                  context,
                  settings,
                  serverMeals != null
                      ? '${time.label} 레시피 $count개를 찾았어요.'
                      : '${profile.displayName}님을 위한 ${welfare ? '복지 서비스' : '레시피'} $count개를 찾았어요.',
                ),
                icon: const Icon(Icons.volume_up_outlined, color: green),
              ),
            ],
          ),
          const SizedBox(height: 14),
          Text(
            serverMeals != null
                ? '추천 ${time.label} 레시피'
                : '${profile.displayName}님을 위한\n${welfare ? '복지 서비스' : '${time.label} 레시피'}',
            style: Theme.of(context).textTheme.headlineSmall,
          ),
          const SizedBox(height: 14),
          Wrap(
            spacing: 7,
            runSpacing: 8,
            children: [
              if (serverMeals == null) Tag('${profile.age}세', color: muted),
              if (welfare) ...[
                Tag(profile.location, color: muted),
                Tag(profile.livesAlone ? '1인 가구' : '동거 가구', color: muted),
              ] else ...[
                if (serverMeals != null) ...[
                  // 서버는 재료로 계산한 같은 열량당 값으로 비교한다(meal-rules-5부터).
                  if (profile.conditions.contains('고혈압'))
                    const Tag('나트륨 적은 메뉴 우선', color: muted),
                  if (profile.conditions.contains('당뇨'))
                    const Tag('탄수화물 적은 메뉴 우선', color: muted),
                ] else
                  for (final c in profile.conditions) Tag(c, color: muted),
                if (profile.softFood) const Tag('부드러운 음식 우선', color: muted),
                if (profile.simpleCooking) const Tag('간단한 조리 우선', color: muted),
                if (profile.allergies.isNotEmpty)
                  Tag('${profile.allergies.join('·')} 제외', color: muted),
              ],
            ],
          ),
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                '추천 ${welfare ? '서비스' : '레시피'} $count개',
                style: Theme.of(context).textTheme.titleLarge,
              ),
              TextButton(
                onPressed: () => Navigator.of(context).pop(),
                child: const Text('조건 수정'),
              ),
            ],
          ),
          if (hasAllergyFilter) const Notice(_allergyNotice),
          if (serverMeals case final recommendations?)
            for (final warning in recommendations.warnings)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Notice(warning),
              ),
          if (count == 0) ...[
            const SizedBox(height: 25),
            const Icon(Icons.search_off_rounded, size: 56, color: muted),
            const SizedBox(height: 16),
            Text(
              welfare ? '관련 복지 정보를 찾지 못했어요.' : '조건에 맞는 레시피가 없어요.',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 21, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 10),
            Text(
              welfare
                  ? '입력 정보를 확인하거나 복지로에서 다른 서비스를 찾아보세요.'
                  : '알레르기 조건은 유지하고 다른 조건을 확인해 주세요.',
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 20),
            OutlinedButton(
              onPressed: () => Navigator.of(context).pop(),
              child: const Text('추천 조건 다시 확인하기'),
            ),
          ],
          if (hasCookingPreference && preferredMeals.isEmpty)
            const Notice('선택한 조리 조건에 맞는 메뉴를 찾지 못했어요.'),
          if (preferredMeals.isNotEmpty) const SectionTitle('조리 조건을 반영한 메뉴'),
          for (final match in preferredMeals)
            _RecipeCard(
              match: match,
              library: library,
              settings: settings,
              showAllergyNotice: hasAllergyFilter,
            ),
          if (hasCookingPreference && otherMeals.isNotEmpty)
            const SectionTitle('다른 추천 메뉴'),
          for (final match in otherMeals)
            _RecipeCard(
              match: match,
              library: library,
              settings: settings,
              showAllergyNotice: hasAllergyFilter,
            ),
          for (final match in services) _WelfareCard(match: match),
          const SizedBox(height: 12),
          if (serverMeals == null)
            Notice(
              welfare
                  ? '입력 정보로 관련 제도를 정리했어요. 신청 자격은 각 서비스의 지원대상·선정기준과 담당 기관에서 확인해 주세요.'
                  : '시간대와 건강 상태별로 정해 둔 예시 메뉴예요. 전문적인 식단 처방은 아니에요.',
            ),
          const SizedBox(height: 12),
          Text(
            welfare
                ? '출처: 복지로 중앙부처복지서비스 API\n전국 사업을 안내해요. 지역별 추가 사업은 포함하지 않아요.'
                : '출처: 식품안전나라 COOKRCP01 API\n알레르기 표기는 재료명 기반이며 원문도 확인해 주세요.',
            style: const TextStyle(fontSize: 13, height: 1.6, color: muted),
          ),
        ],
      ),
    );
  }
}

class _RecipeImage extends StatelessWidget {
  const _RecipeImage({
    required this.recipe,
    required this.width,
    required this.height,
  });
  final Recipe recipe;
  final double width, height;

  @override
  Widget build(BuildContext context) {
    final cacheHeight = (height * MediaQuery.devicePixelRatioOf(context))
        .ceil();
    if (!recipe.fromServer) {
      return Image.asset(
        recipe.image,
        width: width,
        height: height,
        cacheHeight: cacheHeight,
        fit: BoxFit.cover,
      );
    }
    final placeholder = Container(
      width: width,
      height: height,
      color: const Color(0xFFF2F2F5),
      child: const Icon(Icons.restaurant_outlined, color: muted),
    );
    final url = recipe.imageUrl;
    if (url == null) return placeholder;
    return Image.network(
      url,
      width: width,
      height: height,
      cacheHeight: cacheHeight,
      fit: BoxFit.cover,
      errorBuilder: (_, _, _) => placeholder,
    );
  }
}

class _RecipeCard extends StatelessWidget {
  const _RecipeCard({
    required this.match,
    required this.settings,
    required this.showAllergyNotice,
    this.library,
  });
  final RecipeMatch match;
  final RecipeLibraryApi? library;
  final AppSettings settings;
  final bool showAllergyNotice;
  @override
  Widget build(BuildContext context) {
    final r = match.recipe;
    return Padding(
      padding: const EdgeInsets.only(bottom: 20),
      child: Material(
        color: Colors.white,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(10),
          side: const BorderSide(color: line),
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: () => Navigator.of(context).push(
            MaterialPageRoute<void>(
              builder: (_) => RecipeDetail(
                recipe: r,
                library: library,
                settings: settings,
                seasonal: match.seasonal,
                showAllergyNotice: showAllergyNotice,
              ),
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsets.all(20),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        ClipRRect(
                          borderRadius: BorderRadius.circular(16),
                          child: _RecipeImage(
                            recipe: r,
                            width: 92,
                            height: 106,
                          ),
                        ),
                        const SizedBox(width: 14),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                r.name,
                                style: const TextStyle(
                                  fontSize: 20,
                                  fontWeight: FontWeight.w700,
                                  height: 1.45,
                                ),
                              ),
                              const SizedBox(height: 8),
                              if (r.method.isNotEmpty) Tag(r.method),
                              const SizedBox(height: 8),
                              Text(
                                cardNutrition(r),
                                style: const TextStyle(
                                  fontSize: 14,
                                  color: muted,
                                  height: 1.5,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 14),
                    if (match.softMatch == true || match.simpleMatch == true)
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          if (match.softMatch == true) const Tag('부드러운 조리'),
                          if (match.simpleMatch == true) const Tag('간단한 조리'),
                        ],
                      ),
                    if (match.simpleMatch != true &&
                        (match.ingredientCount ?? 0) > 0 &&
                        r.steps.isNotEmpty &&
                        r.missingStepNumbers.isEmpty)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 8),
                        child: Text(
                          '재료 ${match.ingredientCount}가지 · 조리 ${r.steps.length}단계',
                        ),
                      ),
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Icon(
                          Icons.check_circle_outline_rounded,
                          color: green,
                          size: 19,
                        ),
                        const SizedBox(width: 7),
                        Expanded(
                          child: Text(
                            match.reasons.join(r.fromServer ? '\n' : ' · '),
                            style: const TextStyle(
                              fontSize: 14,
                              color: green,
                              height: 1.5,
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 14),
                    const Row(
                      children: [
                        Expanded(
                          child: Text(
                            '레시피 자세히 보기',
                            style: TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.w700,
                              color: green,
                            ),
                          ),
                        ),
                        SizedBox(width: 8),
                        Icon(
                          Icons.arrow_forward_rounded,
                          size: 19,
                          color: green,
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _WelfareCard extends StatelessWidget {
  const _WelfareCard({required this.match});
  final WelfareMatch match;
  @override
  Widget build(BuildContext context) {
    final service = match.service;
    final icon = switch (service.iconName) {
      'meal' => Icons.restaurant_rounded,
      'care' => Icons.favorite_border_rounded,
      'location' => Icons.location_on_outlined,
      'living' => Icons.account_balance_wallet_outlined,
      _ => Icons.local_florist_outlined,
    };
    return Container(
      margin: const EdgeInsets.only(bottom: 16),
      padding: const EdgeInsets.all(21),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: line),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: const Color(0xFFFBECE2),
                  borderRadius: BorderRadius.circular(15),
                ),
                child: Icon(icon, color: const Color(0xFFB96543), size: 27),
              ),
              const SizedBox(width: 12),
              Tag(service.category),
              const Spacer(),
              Text(
                '${service.year}년',
                style: const TextStyle(fontSize: 13, color: muted),
              ),
            ],
          ),
          const SizedBox(height: 18),
          Text(service.title, style: Theme.of(context).textTheme.titleLarge),
          const SizedBox(height: 10),
          Text(
            service.description,
            style: const TextStyle(fontSize: 16, height: 1.65, color: muted),
          ),
          const SizedBox(height: 16),
          Wrap(
            spacing: 7,
            runSpacing: 7,
            children: match.reasons.map(Tag.new).toList(),
          ),
          const SizedBox(height: 12),
          Material(
            color: Colors.white,
            child: ExpansionTile(
              tilePadding: EdgeInsets.zero,
              childrenPadding: const EdgeInsets.only(bottom: 12),
              title: const Text('지원 대상과 혜택 보기', style: TextStyle(fontSize: 17)),
              children: [
                for (final section in [
                  ('지원 대상', service.targetDetails),
                  ('선정 기준', service.selectionCriteria),
                  ('지원 내용', service.benefits),
                ])
                  if (section.$2.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Text(
                            section.$1,
                            style: const TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          const SizedBox(height: 8),
                          Text(
                            section.$2,
                            style: const TextStyle(fontSize: 16, height: 1.6),
                          ),
                        ],
                      ),
                    ),
              ],
            ),
          ),
          const SizedBox(height: 18),
          SizedBox(
            width: double.infinity,
            child: OutlinedButton.icon(
              onPressed: () => openLink(context, Uri.parse(service.sourceUrl)),
              icon: const Icon(Icons.open_in_new_rounded, size: 18),
              label: const Text('복지로 상세 보기'),
            ),
          ),
        ],
      ),
    );
  }
}

class RecipeDetail extends StatelessWidget {
  const RecipeDetail({
    required this.recipe,
    required this.settings,
    this.seasonal = const [],
    this.showAllergyNotice = false,
    this.library,
    super.key,
  });
  final Recipe recipe;
  final RecipeLibraryApi? library;
  final AppSettings settings;
  final List<SeasonalIngredient> seasonal;
  final bool showAllergyNotice;
  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('레시피 살펴보기')),
    body: ListView(
      key: const Key('recipe-detail-scroll'),
      padding: const EdgeInsets.fromLTRB(22, 8, 22, 28),
      children: [
        ClipRRect(
          borderRadius: BorderRadius.circular(24),
          child: _RecipeImage(
            recipe: recipe,
            height: 240,
            width: double.infinity,
          ),
        ),
        const SizedBox(height: 22),
        Text(recipe.name, style: Theme.of(context).textTheme.headlineSmall),
        OutlinedButton.icon(
          key: const Key('recommendation-recipe-share'),
          onPressed: () =>
              previewShare(context, ShareContent.recommendation(recipe)),
          icon: const Icon(Icons.share_outlined),
          label: const Text('레시피 공유하기'),
        ),
        if (recipe.fromServer && library != null)
          RecipeActions(
            api: library!,
            recipe: RecipeChoice(
              recipe.id,
              recipe.name,
              revisionId: recipe.revisionId,
            ),
          ),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            if (recipe.method.isNotEmpty) Tag(recipe.method),
            for (final allergen in recipe.allergens)
              Tag('$allergen 포함', color: const Color(0xFFAE652F)),
          ],
        ),
        if (showAllergyNotice) const Notice(_allergyNotice),
        const SectionTitle('영양 정보'),
        if (recipe.computed case final computed?) ...[
          // 레시피 상세 화면(server_recipe_screens)과 같은 기준: 재료로 계산한 값을 먼저, 원천 표기는 참고로.
          Text(
            computedTitle(computed),
            key: const Key('recommendation-computed-nutrition'),
            style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 10,
            runSpacing: 10,
            children: [
              _Nutrient('열량', _computedAmount(computed, 'energy_kcal')),
              _Nutrient('단백질', _computedAmount(computed, 'protein_g')),
              _Nutrient('탄수화물', _computedAmount(computed, 'carbohydrate_g')),
              _Nutrient('나트륨', _computedAmount(computed, 'sodium_mg')),
            ],
          ),
          if (computed.perServing == null) ...[
            const SizedBox(height: 10),
            const Text(
              '몇 인분인지 원문에 없어 재료 전체를 합한 값이에요. 한 번에 드시는 양은 이보다 적을 수 있어요.',
              style: TextStyle(fontSize: 13, color: muted, height: 1.5),
            ),
          ],
          for (final notice in computed.notices) ...[
            const SizedBox(height: 10),
            Notice(
              notice.itemNames.isEmpty
                  ? notice.label
                  : '${notice.label}\n${notice.itemNames.join(', ')}',
            ),
          ],
          const SizedBox(height: 10),
          Text(
            '원문 표기(1인분 기준 미확인): 열량 ${nutrientLabel(recipe.calories, 'kcal')} · 나트륨 ${nutrientLabel(recipe.sodium, 'mg')}',
            style: const TextStyle(fontSize: 13, color: muted, height: 1.5),
          ),
        ] else ...[
          Wrap(
            spacing: 10,
            runSpacing: 10,
            children: [
              _Nutrient('열량', nutrientLabel(recipe.calories, 'kcal')),
              _Nutrient('단백질', nutrientLabel(recipe.protein, 'g')),
              _Nutrient('탄수화물', nutrientLabel(recipe.carbs, 'g')),
              _Nutrient('나트륨', nutrientLabel(recipe.sodium, 'mg')),
            ],
          ),
          const SizedBox(height: 10),
          const Text(
            '공공데이터 제공 수치 · 섭취량에 따라 달라져요.',
            style: TextStyle(fontSize: 13, color: muted),
          ),
        ],
        SectionTitle(
          '준비할 재료',
          trailing: IconButton(
            tooltip: '재료 읽어주기',
            onPressed: () => readAloud(context, settings, recipe.ingredients),
            icon: const Icon(Icons.volume_up_outlined, color: green),
          ),
        ),
        _IngredientList(source: recipe.ingredients),
        if (seasonal.isNotEmpty) ...[
          const SectionTitle('제철 재료와 출처'),
          for (final item in seasonal) ...[
            Text(
              '${item.name}${item.month == null ? '' : ' · ${item.month}월 재료'}',
            ),
            if (item.sourceUrl case final source?)
              OutlinedButton.icon(
                onPressed: () => openLink(context, source),
                icon: const Icon(Icons.open_in_new),
                label: const Text('공식 제철 자료 보기'),
              ),
            if (item.shoppingUrl case final url?)
              IngredientShoppingButton(name: item.name, url: url),
          ],
        ],
        SectionTitle(
          '조리 방법',
          trailing: recipe.steps.isEmpty
              ? null
              : IconButton(
                  tooltip: '전체 조리 방법 읽어주기',
                  onPressed: () =>
                      readAloud(context, settings, recipe.steps.join('\n')),
                  icon: const Icon(Icons.volume_up_outlined, color: green),
                ),
        ),
        if (recipe.steps.isEmpty)
          const Notice('원본 데이터에 조리 방법이 제공되지 않았어요.')
        else ...[
          if (recipe.missingStepNumbers.isNotEmpty) ...[
            Notice(
              '원본 데이터에 ${recipe.missingStepNumbers.join('·')}단계가 없어 제공된 단계만 표시해요.',
            ),
            const SizedBox(height: 16),
          ],
          for (var i = 0; i < recipe.steps.length; i++)
            Padding(
              key: Key('recipe-step-$i'),
              padding: const EdgeInsets.only(bottom: 20),
              child: Text(
                recipe.steps[i],
                style: Theme.of(context).textTheme.bodyLarge,
              ),
            ),
        ],
        const SizedBox(height: 24),
        FilledButton.icon(
          onPressed: recipe.steps.isEmpty
              ? null
              : () => Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) => CookingScreen(
                      recipeName: recipe.name,
                      steps: recipe.steps,
                      settings: settings,
                    ),
                  ),
                ),
          icon: const Icon(Icons.soup_kitchen_outlined),
          label: const Text('한 단계씩 따라 만들기'),
        ),
        const SizedBox(height: 20),
        TextButton.icon(
          onPressed: () => openLink(
            context,
            Uri.parse('https://www.foodsafetykorea.go.kr/'),
          ),
          icon: const Icon(Icons.open_in_new_rounded, size: 18),
          label: const Text('출처: 식품안전나라'),
        ),
      ],
    ),
  );
}

class _IngredientList extends StatelessWidget {
  const _IngredientList({required this.source});
  final String source;

  @override
  Widget build(BuildContext context) {
    final groups = parseRecipeIngredients(source);
    if (groups.isEmpty) {
      return const Notice('재료 정보가 제공되지 않았어요.');
    }
    return Column(
      key: const Key('recipe-ingredients'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < groups.length; i++) ...[
          if (i > 0) const SizedBox(height: 20),
          if (groups[i].title != null) ...[
            Text(
              groups[i].title!,
              style: const TextStyle(
                fontSize: 19,
                fontWeight: FontWeight.w700,
                color: green,
                height: 1.5,
              ),
            ),
            const SizedBox(height: 8),
          ],
          Container(
            decoration: BoxDecoration(
              color: const Color(0xFFF5F8F6),
              border: Border.all(color: line),
              borderRadius: BorderRadius.circular(12),
            ),
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (var j = 0; j < groups[i].items.length; j++) ...[
                  if (j > 0) const Divider(height: 1),
                  Padding(
                    key: Key('ingredient-$i-$j'),
                    padding: const EdgeInsets.symmetric(vertical: 14),
                    child: Wrap(
                      alignment: WrapAlignment.spaceBetween,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      spacing: 16,
                      runSpacing: 6,
                      children: [
                        Text(
                          groups[i].items[j].name,
                          style: const TextStyle(
                            fontSize: 20,
                            fontWeight: FontWeight.w700,
                            height: 1.5,
                          ),
                        ),
                        if (groups[i].items[j].quantity != null)
                          Text(
                            groups[i].items[j].quantity!,
                            style: const TextStyle(
                              fontSize: 18,
                              fontWeight: FontWeight.w600,
                              color: green,
                              height: 1.5,
                            ),
                          ),
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),
        ],
      ],
    );
  }
}

class _Nutrient extends StatelessWidget {
  const _Nutrient(this.label, this.value);
  final String label, value;
  @override
  Widget build(BuildContext context) => Container(
    width: (MediaQuery.sizeOf(context).width - 54) / 2,
    padding: const EdgeInsets.all(16),
    decoration: BoxDecoration(
      color: Colors.white,
      borderRadius: BorderRadius.circular(16),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: const TextStyle(fontSize: 14, color: muted)),
        const SizedBox(height: 7),
        Text(
          value,
          style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w700),
        ),
      ],
    ),
  );
}

class CookingScreen extends StatefulWidget {
  const CookingScreen({
    required this.recipeName,
    required this.steps,
    required this.settings,
    super.key,
  });
  final String recipeName;
  final List<String> steps;
  final AppSettings settings;
  @override
  State<CookingScreen> createState() => _CookingScreenState();
}

class _CookingScreenState extends State<CookingScreen> {
  int step = 0, remaining = 0;
  Timer? timer;
  void startTimer() {
    timer?.cancel();
    setState(() => remaining = 60);
    timer = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted) {
        t.cancel();
        return;
      }
      setState(() => remaining--);
      if (remaining == 0) {
        t.cancel();
        showMessage(context, '1분이 지났어요.');
        if (widget.settings.voice) {
          readAloud(context, widget.settings, '1분이 지났어요.');
        }
      }
    });
  }

  @override
  void dispose() {
    timer?.cancel();
    widget.settings.stop();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('천천히 따라 만들어요')),
    body: ListView(
      padding: const EdgeInsets.all(24),
      children: [
        Text(widget.recipeName, style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 24),
        Tag('제공된 단계 ${step + 1} / ${widget.steps.length}'),
        const SizedBox(height: 25),
        Text(
          widget.steps[step],
          style: const TextStyle(
            fontSize: 26,
            height: 1.8,
            fontWeight: FontWeight.w600,
          ),
        ),
        const SizedBox(height: 32),
        OutlinedButton.icon(
          onPressed: () =>
              readAloud(context, widget.settings, widget.steps[step]),
          icon: const Icon(Icons.volume_up_outlined),
          label: const Text('이 단계 읽어주기'),
        ),
        const SizedBox(height: 12),
        OutlinedButton.icon(
          onPressed: remaining > 0
              ? () {
                  timer?.cancel();
                  setState(() => remaining = 0);
                }
              : startTimer,
          icon: const Icon(Icons.timer_outlined),
          label: Text(remaining > 0 ? '$remaining초 남음 · 타이머 취소' : '1분 타이머 시작'),
        ),
        const SizedBox(height: 30),
        Row(
          children: [
            if (step > 0) ...[
              Expanded(
                child: OutlinedButton(
                  onPressed: () {
                    widget.settings.stop();
                    setState(() => step--);
                  },
                  child: const Text('이전 단계'),
                ),
              ),
              const SizedBox(width: 12),
            ],
            Expanded(
              child: FilledButton(
                onPressed: () {
                  if (step == widget.steps.length - 1) {
                    Navigator.of(context).pop();
                  } else {
                    widget.settings.stop();
                    setState(() => step++);
                  }
                },
                child: Text(
                  step == widget.steps.length - 1 ? '조리 마치기' : '다음 단계',
                ),
              ),
            ),
          ],
        ),
      ],
    ),
  );
}

/// 추천 카드 한 줄 요약. 서버 레시피면 재료로 계산한 값(1인분을 알 때만 1인분, 아니면 전체).
String cardNutrition(Recipe recipe) {
  final computed = recipe.computed;
  if (computed == null) {
    return '${nutrientLabel(recipe.calories, 'kcal')} · 단백질 ${nutrientLabel(recipe.protein, 'g')}';
  }
  final basis = computed.perServing != null ? '1인분' : '전체';
  final partial = computed.complete ? '' : ' (일부 재료)';
  return '$basis ${nutrientLabel(computed.shown.energyKcal, 'kcal')} · 단백질 ${nutrientLabel(computed.shown.proteinG, 'g')}$partial';
}

String computedTitle(ComputedNutrition computed) {
  final servings = computed.servings;
  if (computed.perServing == null || servings == null) return '레시피 전체 (재료 기준)';
  final count = servings == servings.roundToDouble()
      ? servings.toInt().toString()
      : servings.toString();
  return '재료로 계산한 1인분 ($count인분 기준)';
}

String _computedAmount(ComputedNutrition computed, String key) {
  final shown = computed.shown;
  final (value, unit) = switch (key) {
    'energy_kcal' => (shown.energyKcal, 'kcal'),
    'protein_g' => (shown.proteinG, 'g'),
    'carbohydrate_g' => (shown.carbohydrateG, 'g'),
    _ => (shown.sodiumMg, 'mg'),
  };
  final text = nutrientLabel(value, unit);
  return computed.partialNutrients.contains(key) && value != null
      ? '$text (일부 재료)'
      : text;
}
