import '../data/recipe_library_api.dart';
import 'recipe_record.dart';
import 'shopping_list.dart';
import 'welfare.dart';
import 'recommendations.dart' as recommendations;

class ShareSection {
  const ShareSection(this.id, this.label, this.text, {this.selected = true});
  final String id, label, text;
  final bool selected;
}

class ShareContent {
  const ShareContent(this.title, this.sections, {this.footer = ''});
  final String title, footer;
  final List<ShareSection> sections;

  String build(Set<String> selected) => [
    '[오늘동행 · $title]',
    for (final section in sections)
      if (selected.contains(section.id)) '${section.label}\n${section.text}',
    if (footer.isNotEmpty) footer,
  ].join('\n\n');

  factory ShareContent.plan(
    DateTime date,
    Map<MealSlot, PlanEntry> plan,
  ) => ShareContent('${_day(date)} 식단표', [
    for (final slot in MealSlot.values)
      if (plan[slot] case final entry?)
        ShareSection(
          slot.name,
          slot.label,
          '${entry.recipe.name}${entry.isActive ? '' : ' (레시피가 갱신되어 확인 필요)'}',
        ),
  ], footer: '메뉴 계획이며 실제로 먹은 기록이나 하루 영양 충족을 뜻하지 않습니다.');

  factory ShareContent.shopping(
    DateTime date,
    ShoppingListData list,
  ) => ShareContent(
    '${_day(date)} 장보기 목록',
    [
      for (var index = 0; index < list.items.length; index++)
        ShareSection(
          '$index',
          list.items[index].name,
          '${list.items[index].checked ? '☑ 준비함' : '□ 준비 필요'} · ${list.items[index].amountText}',
          selected: !list.items[index].checked,
        ),
    ],
    footer: [
      '식단의 메뉴를 한 번씩 만들 때의 원문 분량입니다. 인분에 맞춰 자동으로 조절하지 않았습니다.',
      ...list.warnings,
    ].join('\n'),
  );

  factory ShareContent.recipe(RecipeRecord recipe) => _recipe(
    recipe.name,
    recipe.recipeId,
    recipe.ingredientsText ?? '재료 정보가 없습니다.',
    [for (final step in recipe.steps) '${step.no}. ${step.text}'],
    recipe.missingStepNos,
  );

  factory ShareContent.recommendation(recommendations.Recipe recipe) => _recipe(
    recipe.name,
    recipe.id,
    recipe.ingredients,
    recipe.steps,
    recipe.missingStepNumbers,
  );

  static ShareContent _recipe(
    String name,
    String id,
    String ingredients,
    List<String> steps,
    List<int> missing,
  ) => ShareContent(
    name,
    [
      ShareSection(
        'ingredients',
        '재료',
        ingredients.trim().isEmpty ? '재료 정보가 없습니다.' : ingredients,
      ),
      ShareSection(
        'steps',
        '조리 방법',
        steps.isEmpty ? '조리 정보가 없습니다.' : steps.join('\n'),
      ),
      ShareSection(
        'source',
        '공식 원천',
        Uri.https(
          'www.foodsafetykorea.go.kr',
          '/portal/cookrcp/cookrcpInfoDtl.do',
          {'menu_grp': 'MENU_NEW03', 'menu_no': '3608', 'rcp_seq': id},
        ).toString(),
      ),
    ],
    footer: [
      '분량은 레시피 원문 기준입니다. 알레르기 재료와 실제 사용량을 확인해 주세요.',
      if (missing.isNotEmpty) '원천에 빠진 조리 단계: ${missing.join(', ')}',
    ].join('\n'),
  );

  factory ShareContent.welfare(WelfareService service) => ShareContent(
    service.title,
    [
      ShareSection('summary', '안내', service.summary),
      ShareSection(
        'target',
        '지원 대상·선정 기준',
        '${service.target}\n${service.selection}',
      ),
      ShareSection('benefit', '지원 내용', service.benefit),
      ShareSection(
        'application',
        '신청 방법',
        service.applications.isEmpty
            ? '공식 문의처에서 확인해 주세요.'
            : service.applications.join('\n\n'),
      ),
      ShareSection(
        'contacts',
        '문의처',
        service.contacts.isEmpty
            ? '자료에 문의처가 없습니다.'
            : service.contacts.join('\n'),
      ),
      ShareSection(
        'source',
        '출처·자료 확인일',
        [
          if (service.officialUrl case final url?)
            url.toString()
          else
            '공식 주소 확인 필요',
          welfareDate(service.checkedAt),
        ].join('\n'),
      ),
    ],
    footer:
        '수급 자격 판정이나 신청 접수가 아닙니다. 신청 전 담당 기관에 확인해 주세요.${service.flagged ? '\n원천 자료에 확인이 필요한 항목이 있습니다.' : ''}',
  );

  static String _day(DateTime date) =>
      '${date.year}년 ${date.month}월 ${date.day}일';
}
