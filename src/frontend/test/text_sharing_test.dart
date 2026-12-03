import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:valueflow/data/recipe_library_api.dart';
import 'package:valueflow/models/recipe_record.dart';
import 'package:valueflow/models/share_content.dart';
import 'package:valueflow/models/shopping_list.dart';
import 'package:valueflow/models/welfare.dart';
import 'package:valueflow/screens/share_preview_screen.dart';
import 'package:valueflow/services/text_sharing.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('valueflow/text-sharing');
  final calls = <MethodCall>[];
  var fail = false;
  setUp(() {
    calls.clear();
    fail = false;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
          calls.add(call);
          if (fail) throw PlatformException(code: 'SHARE_UNAVAILABLE');
          return null;
        });
  });
  tearDown(
    () => TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, null),
  );

  test(
    'shopping defaults to unprepared items and preserves source amounts without internal keys',
    () {
      final content = ShareContent.shopping(
        DateTime(2026, 12, 2),
        const ShoppingListData(
          [
            ShoppingItem(
              key: 'private-key',
              sourceHash: 'private-hash',
              name: '두부',
              amountText: '1모 (원문)',
              checked: false,
              sources: [],
            ),
            ShoppingItem(
              key: 'other-key',
              sourceHash: 'other-hash',
              name: '달걀',
              amountText: '2개',
              checked: true,
              sources: [],
            ),
          ],
          ['분량을 확인해 주세요.'],
        ),
      );
      final text = content.build({
        for (final section in content.sections)
          if (section.selected) section.id,
      });
      expect(text, contains('두부\n□ 준비 필요 · 1모 (원문)'));
      expect(text, isNot(contains('달걀')));
      expect(text, isNot(contains('private-')));
      expect(text, contains('자동으로 조절하지 않았습니다'));
      expect(text, contains('분량을 확인해 주세요.'));
    },
  );

  test('plan excludes identifiers and labels withdrawn recipe revisions', () {
    final content = ShareContent.plan(DateTime(2026, 12, 2), const {
      MealSlot.breakfast: PlanEntry(
        RecipeChoice('private-recipe-id', '쌀죽', revisionId: 'private-revision'),
        isActive: false,
      ),
      MealSlot.lunch: PlanEntry(RecipeChoice('2', '두부국'), isActive: true),
    });
    final text = content.build({'breakfast'});
    expect(text, contains('아침\n쌀죽 (레시피가 갱신되어 확인 필요)'));
    expect(text, isNot(contains('두부국')));
    expect(text, isNot(contains('private-')));
  });

  test('recipe shares source ingredients and original numbered steps', () {
    final sample = jsonDecode(
      File('../../docs/설계/api_examples.json').readAsStringSync(),
    );
    final recipe = RecipeRecord.fromJson(
      sample['responses']['recipe_detail']['data'],
    );
    final text = ShareContent.recipe(
      recipe,
    ).build({'ingredients', 'steps', 'source'});
    expect(text, contains(recipe.ingredientsText!));
    for (final step in recipe.steps) {
      expect(text, contains('${step.no}. ${step.text}'));
    }
    expect(text, contains('https://www.foodsafetykorea.go.kr/'));
    expect(text, isNot(contains('revision_id')));
  });

  test(
    'welfare contains public guidance and evidence but never private notes or profile fields',
    () {
      final service = WelfareService.fromJson({
        'service_id': 'WLF1',
        'title': '공식 지원 안내',
        'summary': '공개 설명',
        'target_text': '지원 대상',
        'selection_text': '선정 기준',
        'benefit_text': '지원 내용',
        'application': [
          {'method': '방문', 'description': '주민센터'},
        ],
        'contacts': [
          {'name': '공식 문의', 'contact': '1234'},
        ],
        'quality_status': 'ok',
        'source': {
          'source_url': 'https://www.bokjiro.go.kr/service',
          'checked_at': '2026-12-01T12:00:00Z',
        },
        'note': '개인 진행 메모',
        'health_conditions': ['개인 건강 상태'],
        'user_id': 'private-user',
      });
      final content = ShareContent.welfare(service);
      final text = content.build({
        for (final section in content.sections) section.id,
      });
      expect(text, contains('https://www.bokjiro.go.kr/service'));
      expect(text, contains('2026.12.01 (한국 시간)'));
      expect(text, contains('수급 자격 판정이나 신청 접수가 아닙니다'));
      expect(text, isNot(contains('개인 진행 메모')));
      expect(text, isNot(contains('개인 건강 상태')));
      expect(text, isNot(contains('private-user')));
    },
  );

  test('empty and oversized shares never call the native chooser', () {
    expect(
      () => const TextSharing().open(subject: '제목', text: ''),
      throwsArgumentError,
    );
    expect(
      () => const TextSharing().open(
        subject: '제목',
        text: '가' * (TextSharing.maxTextLength + 1),
      ),
      throwsArgumentError,
    );
    expect(calls, isEmpty);
  });

  testWidgets(
    'selection changes the exact payload and opening is never called delivery',
    (tester) async {
      await tester.pumpWidget(
        const MaterialApp(
          home: SharePreviewScreen(
            content: ShareContent('식단표', [
              ShareSection('breakfast', '아침', '쌀죽'),
              ShareSection('lunch', '점심', '두부국'),
            ]),
          ),
        ),
      );
      expect(calls, isEmpty);
      await tester.tap(find.byKey(const Key('share-section-lunch')));
      await tester.pumpAndSettle();
      final preview = tester
          .widget<SelectableText>(find.byKey(const Key('share-preview-text')))
          .data!;
      expect(preview, isNot(contains('두부국')));
      await tester.ensureVisible(find.byKey(const Key('share-open-chooser')));
      await tester.tap(find.byKey(const Key('share-open-chooser')));
      await tester.pumpAndSettle();
      expect(calls.single.method, 'shareText');
      expect(calls.single.arguments, {'subject': '식단표', 'text': preview});
      expect(find.textContaining('공유할 앱을 고르는 화면을 열었어요'), findsOneWidget);
      expect(find.text('전송 완료'), findsNothing);
    },
  );

  testWidgets(
    'no selected section disables sharing and failed chooser preserves the preview',
    (tester) async {
      fail = true;
      await tester.pumpWidget(
        const MaterialApp(
          home: SharePreviewScreen(
            content: ShareContent('장보기', [
              ShareSection('item', '두부', '1모', selected: false),
            ]),
          ),
        ),
      );
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('share-open-chooser')))
            .onPressed,
        isNull,
      );
      await tester.tap(find.byKey(const Key('share-section-item')));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.byKey(const Key('share-open-chooser')));
      await tester.tap(find.byKey(const Key('share-open-chooser')));
      await tester.pumpAndSettle();
      expect(find.textContaining('공유 화면을 열지 못했어요'), findsOneWidget);
      expect(
        tester
            .widget<CheckboxListTile>(
              find.byKey(const Key('share-section-item')),
            )
            .value,
        true,
      );
      fail = false;
      await tester.ensureVisible(find.byKey(const Key('share-open-chooser')));
      await tester.tap(find.byKey(const Key('share-open-chooser')));
      await tester.pumpAndSettle();
      expect(calls, hasLength(2));
    },
  );

  testWidgets('cancelling the preview never opens the native chooser', (
    tester,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () => previewShare(
                context,
                const ShareContent('식단표', [
                  ShareSection('breakfast', '아침', '쌀죽'),
                ]),
              ),
              child: const Text('미리보기 열기'),
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('미리보기 열기'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('취소'));
    await tester.tap(find.text('취소'));
    await tester.pumpAndSettle();
    expect(find.text('미리보기 열기'), findsOneWidget);
    expect(calls, isEmpty);
  });

  testWidgets(
    'large text on a narrow screen keeps content and sharing reachable',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(360, 800));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        MaterialApp(
          builder: (context, child) => MediaQuery.withClampedTextScaling(
            minScaleFactor: 1.4,
            child: child!,
          ),
          home: const SharePreviewScreen(
            content: ShareContent('장보기', [
              ShareSection('item', '두부', '원문 분량: 1모 · 인분 자동 조절 없음'),
            ]),
          ),
        ),
      );
      await tester.scrollUntilVisible(
        find.byKey(const Key('share-open-chooser')),
        250,
        scrollable: find
            .descendant(
              of: find.byKey(const Key('share-preview-list')),
              matching: find.byType(Scrollable),
            )
            .first,
      );
      await tester.tap(find.byKey(const Key('share-open-chooser')));
      await tester.pumpAndSettle();
      expect(calls, hasLength(1));
      expect(tester.takeException(), isNull);
    },
  );
}
