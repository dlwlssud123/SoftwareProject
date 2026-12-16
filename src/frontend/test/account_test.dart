import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:valueflow/app.dart';
import 'package:valueflow/core/network/api_client.dart';
import 'package:valueflow/data/auth_api.dart';
import 'package:valueflow/data/demo_repository.dart';
import 'package:valueflow/data/profile_api.dart';
import 'package:valueflow/services/account.dart';
import 'package:valueflow/services/settings.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const storage = FlutterSecureStorage();
  const serverUrl = 'https://example.test';
  const storageKey = 'service-session:$serverUrl';
  final token = List.filled(43, 'a').join();
  var guestCount = 0;
  var linked = false;
  var conflict = false;
  var revoked = false;
  Map<String, dynamic>? preferences;
  final updates = <Map<String, dynamic>>[];

  setUp(() {
    FlutterSecureStorage.setMockInitialValues({});
    guestCount = 0;
    linked = false;
    conflict = false;
    revoked = false;
    preferences = null;
    updates.clear();
  });

  Account account() {
    final dio = Dio(BaseOptions(baseUrl: serverUrl));
    dio.interceptors.add(
      InterceptorsWrapper(
        onRequest: (options, handler) {
          final path = options.path;
          final isGuest = path.endsWith('/guest');
          final isLink = path.endsWith('/kakao/link');
          final isLogout = path.endsWith('/session');
          if (isGuest) {
            guestCount++;
          } else {
            expect(options.headers['Authorization'], 'Bearer $token');
            expect(options.followRedirects, isFalse);
          }
          if (path == '/api/v1/profile') {
            if (options.method == 'PATCH') {
              final update = Map<String, dynamic>.from(options.data as Map);
              updates.add(update);
              preferences = update['consent'] == false
                  ? null
                  : {
                      ...?preferences,
                      ...Map<String, dynamic>.from(
                        update['preferences'] as Map,
                      ),
                    };
            } else {
              expect(options.method, 'GET');
            }
            handler.resolve(
              Response(
                requestOptions: options,
                data: {
                  'data': preferences == null
                      ? null
                      : {'preferences': preferences},
                },
              ),
            );
            return;
          }
          if (isLink) {
            expect(options.data, {'access_token': 'synthetic-kakao-token'});
            if (conflict) {
              handler.reject(
                DioException.badResponse(
                  statusCode: 409,
                  requestOptions: options,
                  response: Response(
                    requestOptions: options,
                    statusCode: 409,
                    data: {
                      'error': {'message': '이미 연결된 계정이에요.'},
                    },
                  ),
                ),
                true,
              );
              return;
            }
            linked = true;
          }
          if (isLogout) revoked = true;
          handler.resolve(
            Response(
              requestOptions: options,
              data: {
                'data': {
                  'user_id': 'guest-1',
                  if (isGuest) 'access_token': token,
                  'expires_at': DateTime.now()
                      .add(const Duration(days: 3))
                      .toIso8601String(),
                  'kakao_linked': linked,
                },
              },
            ),
          );
        },
      ),
    );
    final client = ApiClient(dio: dio);
    return Account(
      AuthApi(client),
      storage,
      profiles: ProfileApi(client),
      serverUrl: serverUrl,
      kakaoEnabled: true,
      getKakaoToken: () async => 'synthetic-kakao-token',
    );
  }

  test('앱 재시작과 카카오 연결 후 게스트 사용자 ID를 유지한다', () async {
    final first = account();
    await first.startGuest();
    expect(await storage.read(key: storageKey), token);
    final restarted = account();
    await restarted.restore();
    expect(restarted.entered, isTrue);
    expect(restarted.session!.userId, first.session!.userId);
    expect(guestCount, 1);

    conflict = true;
    await restarted.connectKakao();
    expect(restarted.message, '이미 연결된 계정이에요.');
    expect(restarted.session!.kakaoLinked, isFalse);
    expect(await storage.read(key: storageKey), token);
    conflict = false;
    await restarted.connectKakao();
    expect(restarted.session!.userId, first.session!.userId);
    expect(restarted.session!.kakaoLinked, isTrue);
  });

  testWidgets('설정에서 로그아웃하면 시작 화면으로 돌아온다', (tester) async {
    final session = account();
    await tester.runAsync(() async {
      await session.startGuest();
      await session.connectKakao();
    });
    await tester.pumpWidget(
      ValueFlowApp(
        repository: const DemoRepository([], []),
        settings: AppSettings(),
        account: session,
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('settings-button')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('로그아웃'));
    await tester.pumpAndSettle();
    expect(revoked, isTrue);
    expect(await storage.read(key: storageKey), isNull);
    expect(find.text('게스트로 시작하기'), findsOneWidget);
    expect(find.text('카카오 로그인'), findsOneWidget);
  });

  testWidgets('게스트 프로필은 동의 후 저장하고 다시 열어 수정하고 철회한다', (tester) async {
    final session = account();
    await tester.runAsync(() => session.startGuest());
    await tester.pumpWidget(
      ValueFlowApp(
        repository: const DemoRepository([], []),
        settings: AppSettings(),
        account: session,
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('settings-button')));
    await tester.pumpAndSettle();
    final manage = find.text('저장할 추천 조건 관리');
    await tester.tap(manage);
    await tester.pumpAndSettle();

    Future<void> tapOnForm(String text) async {
      final target = find.text(text);
      await tester.dragUntilVisible(
        target,
        find.byType(SingleChildScrollView).first,
        const Offset(0, -300),
      );
      await tester.ensureVisible(target);
      await tester.tap(target);
      await tester.pumpAndSettle();
    }

    Finder field(String label) => find.widgetWithText(TextFormField, label);
    await tester.enterText(field('나이 (선택)'), '72');
    await tapOnForm('달걀');
    await tapOnForm('추천 조건 저장');
    expect(updates, isEmpty);
    expect(find.text('서버 저장에 동의해 주세요.'), findsOneWidget);

    await tapOnForm('추천 조건을 서버에 저장하는 데 동의해요.');
    await tapOnForm('추천 조건 저장');
    expect(updates.single['consent'], isTrue);
    expect(preferences!['age'], 72);
    expect(preferences!['exclude_allergens'], ['알류']);

    await tester.tap(find.byType(BackButton));
    await tester.pumpAndSettle();
    await tester.tap(manage);
    await tester.pumpAndSettle();
    expect(find.text('72'), findsOneWidget);
    await tester.enterText(field('나이 (선택)'), '73');
    await tapOnForm('추천 조건 저장');
    expect(updates.last, {
      'preferences': {'age': 73},
    });
    expect(preferences!['age'], 73);

    await tapOnForm('저장 동의 철회');
    await tester.tap(find.text('철회하고 삭제'));
    await tester.pumpAndSettle();
    expect(updates.last, {'consent': false});
    expect(preferences, isNull);
    expect(find.text('저장 동의 철회'), findsNothing);
  });
}
