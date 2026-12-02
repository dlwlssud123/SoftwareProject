import 'package:flutter/services.dart';

class TextSharing {
  const TextSharing({
    this.channel = const MethodChannel('valueflow/text-sharing'),
  });

  final MethodChannel channel;
  static const maxTextLength = 50000;

  Future<void> open({required String subject, required String text}) {
    if (subject.trim().isEmpty ||
        subject.length > 300 ||
        text.trim().isEmpty ||
        text.length > maxTextLength) {
      throw ArgumentError('공유할 내용을 줄이거나 다시 선택해 주세요.');
    }
    return channel.invokeMethod<void>('shareText', {
      'subject': subject,
      'text': text,
    });
  }
}
