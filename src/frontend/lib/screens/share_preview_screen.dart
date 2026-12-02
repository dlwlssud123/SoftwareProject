import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../models/share_content.dart';
import '../services/text_sharing.dart';
import '../widgets/common.dart';

class SharePreviewScreen extends StatefulWidget {
  const SharePreviewScreen({
    required this.content,
    this.sharing = const TextSharing(),
    super.key,
  });
  final ShareContent content;
  final TextSharing sharing;

  @override
  State<SharePreviewScreen> createState() => _SharePreviewScreenState();
}

class _SharePreviewScreenState extends State<SharePreviewScreen> {
  late final Set<String> _selected = {
    for (final section in widget.content.sections)
      if (section.selected) section.id,
  };
  bool _busy = false;
  String? _error;

  Future<void> _share() async {
    if (_busy || _selected.isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.sharing.open(
        subject: widget.content.title,
        text: widget.content.build(_selected),
      );
      if (mounted) {
        showMessage(context, '공유할 앱을 고르는 화면을 열었어요. 전송 여부는 선택한 앱에서 확인해 주세요.');
      }
    } on MissingPluginException {
      if (mounted) {
        setState(() => _error = '이 기기에서는 공유 화면을 열 수 없어요. Android 앱에서 이용해 주세요.');
      }
    } on PlatformException {
      if (mounted) {
        setState(() => _error = '공유 화면을 열지 못했어요. 선택한 내용을 유지했으니 다시 시도해 주세요.');
      }
    } on ArgumentError catch (error) {
      if (mounted) setState(() => _error = '${error.message}');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final text = widget.content.build(_selected);
    return Scaffold(
      appBar: AppBar(title: const Text('공유할 내용 확인')),
      body: ListView(
        key: const Key('share-preview-list'),
        padding: const EdgeInsets.all(20),
        children: [
          const Notice(
            '보낼 항목을 고르고 아래 내용을 확인해 주세요. 건강 상태·계정 정보·복지 진행 메모는 포함하지 않아요. 받을 사람은 다음 공유 화면에서 직접 선택해요.',
          ),
          for (final section in widget.content.sections)
            CheckboxListTile(
              key: Key('share-section-${section.id}'),
              controlAffinity: ListTileControlAffinity.leading,
              title: Text(section.label),
              value: _selected.contains(section.id),
              onChanged: _busy
                  ? null
                  : (value) => setState(() {
                      value == true
                          ? _selected.add(section.id)
                          : _selected.remove(section.id);
                    }),
            ),
          if (widget.content.sections.isEmpty) const Text('공유할 항목이 없어요.'),
          const SectionTitle('보낼 내용 미리보기'),
          SelectableText(text, key: const Key('share-preview-text')),
          if (_error != null)
            Semantics(liveRegion: true, child: Notice(_error!)),
          if (text.length > TextSharing.maxTextLength)
            const Notice('내용이 길어요. 공유할 항목을 줄여 주세요.'),
          const SizedBox(height: 20),
          FilledButton.icon(
            key: const Key('share-open-chooser'),
            onPressed:
                _busy ||
                    _selected.isEmpty ||
                    text.length > TextSharing.maxTextLength
                ? null
                : _share,
            icon: const Icon(Icons.share_outlined),
            label: Text(_busy ? '공유 화면 여는 중' : '공유할 앱 선택'),
          ),
          TextButton(
            onPressed: _busy ? null : () => Navigator.of(context).pop(),
            child: const Text('취소'),
          ),
        ],
      ),
    );
  }
}

Future<void> previewShare(BuildContext context, ShareContent content) =>
    Navigator.of(context).push<void>(
      MaterialPageRoute(builder: (_) => SharePreviewScreen(content: content)),
    );
