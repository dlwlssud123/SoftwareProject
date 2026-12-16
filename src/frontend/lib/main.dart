import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:kakao_flutter_sdk_user/kakao_flutter_sdk_user.dart'
    show KakaoSdk;

import 'app.dart';
import 'core/network/api_client.dart';
import 'core/network/api_config.dart';
import 'data/auth_api.dart';
import 'data/demo_repository.dart';
import 'data/profile_api.dart';
import 'services/account.dart';
import 'services/settings.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  SystemChrome.setSystemUIOverlayStyle(
    const SystemUiOverlayStyle(
      statusBarColor: Colors.transparent,
      statusBarIconBrightness: Brightness.dark,
      systemNavigationBarColor: Colors.white,
      systemNavigationBarIconBrightness: Brightness.dark,
    ),
  );
  final repository = await DemoRepository.load();
  final settings = await AppSettings.load();
  final server = Uri.tryParse(ApiConfig.baseUrl);
  Account? account;
  if (server != null &&
      server.hasAuthority &&
      server.host.isNotEmpty &&
      (server.scheme == 'https' ||
          (kDebugMode &&
              server.scheme == 'http' &&
              const {
                '10.0.2.2',
                '127.0.0.1',
                'localhost',
              }.contains(server.host)))) {
    const nativeKey = String.fromEnvironment('KAKAO_NATIVE_APP_KEY');
    var kakaoEnabled = false;
    if (nativeKey.isNotEmpty &&
        !kIsWeb &&
        defaultTargetPlatform == TargetPlatform.android) {
      try {
        await KakaoSdk.init(nativeAppKey: nativeKey);
        kakaoEnabled = true;
      } on Exception {
        // Keep guest access available if the native SDK cannot start.
      }
    }
    final client = ApiClient();
    account = Account(
      AuthApi(client),
      const FlutterSecureStorage(),
      profiles: ProfileApi(client),
      serverUrl: server.origin,
      kakaoEnabled: kakaoEnabled,
    );
    account.restore();
  }
  runApp(
    ValueFlowApp(repository: repository, settings: settings, account: account),
  );
}
