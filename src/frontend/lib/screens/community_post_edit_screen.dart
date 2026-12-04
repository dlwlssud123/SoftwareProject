import 'package:flutter/material.dart';

import '../core/network/api_exception.dart';
import '../data/community_api.dart';
import '../models/community.dart';
import '../widgets/common.dart';

class CommunityPostEditScreen extends StatefulWidget {
  const CommunityPostEditScreen({
    required this.api,
    required this.post,
    super.key,
  });
  final CommunityApi api;
  final CommunityPost post;

  @override
  State<CommunityPostEditScreen> createState() =>
      _CommunityPostEditScreenState();
}

class _CommunityPostEditScreenState extends State<CommunityPostEditScreen> {
  final form = GlobalKey<FormState>();
  late final title = TextEditingController(text: widget.post.title);
  late final body = TextEditingController(text: widget.post.body);
  late CommunityPost baseline = widget.post;
  late CommunityCategory category = widget.post.category;
  late final String? owner;
  CommunityPost? latest;
  ({CommunityCategory category, String title, String body})? attempt;
  bool busy = false, confirming = false, leaving = false;
  bool needsCheck = false, unavailable = false, allowPop = false;
  String? error;

  bool get validOwner => owner != null && widget.api.owner == owner;
  bool get changed =>
      category != baseline.category ||
      title.text.trim() != baseline.title ||
      body.text.trim() != baseline.body;

  @override
  void initState() {
    super.initState();
    owner = widget.api.owner;
    widget.api.identity.addListener(_identityChanged);
  }

  void _identityChanged() {
    if (mounted && !validOwner) {
      title.clear();
      body.clear();
      setState(() {});
    }
  }

  @override
  void dispose() {
    widget.api.identity.removeListener(_identityChanged);
    title.dispose();
    body.dispose();
    super.dispose();
  }

  Future<bool> _confirm(String heading, String message, String action) async =>
      await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: Text(heading),
          scrollable: true,
          content: Text(message),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('취소'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: Text(action),
            ),
          ],
        ),
      ) ??
      false;

  Future<void> _leave() async {
    if (busy || confirming || leaving || allowPop) return;
    leaving = true;
    try {
      if ((changed || needsCheck) &&
          validOwner &&
          !await _confirm(
            '글 수정을 그만둘까요?',
            needsCheck
                ? '전송한 수정의 반영 여부가 확인되지 않았어요. 입력 내용을 버리고 나갈까요?'
                : '저장하지 않은 수정 내용은 사라져요.',
            '나가기',
          )) {
        return;
      }
      if (!mounted) return;
      setState(() => allowPop = true);
      await WidgetsBinding.instance.endOfFrame;
      if (mounted) Navigator.pop(context);
    } finally {
      leaving = false;
    }
  }

  Future<void> _finish(CommunityPost post) async {
    if (!mounted || !validOwner) return;
    setState(() {
      allowPop = true;
      busy = false;
    });
    await WidgetsBinding.instance.endOfFrame;
    if (mounted && validOwner) Navigator.pop(context, post);
  }

  Future<void> _save() async {
    if (busy ||
        confirming ||
        needsCheck ||
        unavailable ||
        !validOwner ||
        !changed ||
        !form.currentState!.validate()) {
      return;
    }
    confirming = true;
    final accepted = await _confirm(
      '수정한 내용을 저장할까요?',
      '개인정보가 없는지 확인해 주세요. 공개 중인 글은 다른 이용자에게 수정된 내용이 보여요. 숨김 상태는 수정해도 유지돼요.',
      '수정 저장',
    );
    confirming = false;
    if (!accepted || !mounted || !validOwner) return;
    final submitted = (
      category: category,
      title: title.text.trim(),
      body: body.text.trim(),
    );
    setState(() {
      busy = true;
      error = null;
      attempt = submitted;
      latest = null;
    });
    try {
      final saved = await widget.api.edit(
        baseline,
        submitted.category,
        submitted.title,
        submitted.body,
      );
      await _finish(saved);
    } on Object catch (e) {
      if (!mounted || !validOwner) return;
      setState(() {
        unavailable = e is ApiException && [403, 404].contains(e.statusCode);
        needsCheck = !(e is ApiException && e.statusCode == 422);
        error = unavailable
            ? '글이 삭제됐거나 수정 권한이 없어요. 내용을 보존했으며 저장할 수 없어요.'
            : needsCheck
            ? '수정 결과를 확인해야 해요. 입력한 내용은 그대로 있어요. 게시된 글을 확인한 뒤 다시 저장해 주세요.'
            : (e as ApiException).message;
      });
    } finally {
      if (mounted && validOwner) setState(() => busy = false);
    }
  }

  Future<void> _check() async {
    if (busy || !validOwner) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final current = await widget.api.detail(baseline.id);
      if (!mounted || !validOwner) return;
      if (!current.isMine || current.status == 'deleted') {
        setState(() {
          unavailable = true;
          error = '이 글은 수정할 수 없어요.';
        });
        return;
      }
      final sent = attempt;
      if (sent != null &&
          current.version > baseline.version &&
          current.category == sent.category &&
          current.title == sent.title &&
          current.body == sent.body &&
          category == sent.category &&
          title.text.trim() == sent.title &&
          body.text.trim() == sent.body) {
        await _finish(current);
        return;
      }
      setState(() {
        latest = current;
        unavailable = false;
      });
    } on Object catch (e) {
      if (mounted && validOwner) {
        setState(() {
          if (e is ApiException && [403, 404].contains(e.statusCode)) {
            unavailable = true;
          }
          error = '게시된 글을 확인하지 못했어요. 입력한 내용은 그대로 있어요. 다시 확인하거나 수정을 그만둘 수 있어요.';
        });
      }
    } finally {
      if (mounted && validOwner) setState(() => busy = false);
    }
  }

  Future<void> _resolve(bool keepDraft) async {
    final current = latest;
    if (current == null || busy || confirming || !validOwner) return;
    confirming = true;
    final accepted = await _confirm(
      keepDraft ? '내 수정 내용을 유지할까요?' : '최신 글로 바꿀까요?',
      keepDraft
          ? '아래에서 확인한 최신 글에 내 수정 내용을 반영해요. 수정 저장을 누르면 입력한 내용으로 바뀝니다.'
          : '지금 입력한 내용을 버리고 확인한 최신 글을 가져옵니다.',
      keepDraft ? '입력 유지' : '최신 글 가져오기',
    );
    confirming = false;
    if (!accepted || !mounted || !validOwner) return;
    setState(() {
      baseline = current;
      if (!keepDraft) {
        title.text = current.title;
        body.text = current.body;
        category = current.category;
      }
      latest = null;
      needsCheck = false;
      unavailable = false;
      attempt = null;
      error = null;
    });
  }

  String? _validate(String? value, int max) =>
      value == null || value.trim().isEmpty
      ? '내용을 입력해 주세요.'
      : value.trim().runes.length > max
      ? '$max자 안에 적어 주세요.'
      : null;

  @override
  Widget build(BuildContext context) {
    if (!validOwner || !widget.post.isMine) {
      return Scaffold(
        appBar: AppBar(title: const Text('이야기 수정')),
        body: const Padding(
          padding: EdgeInsets.all(24),
          child: Text('계정을 확인한 뒤 내 글을 다시 열어 주세요.'),
        ),
      );
    }
    return PopScope(
      canPop: allowPop,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _leave();
      },
      child: Scaffold(
        appBar: AppBar(title: const Text('이야기 수정')),
        body: Form(
          key: form,
          child: ListView(
            padding: const EdgeInsets.all(20),
            children: [
              const Notice('이름·주소·전화번호·건강정보는 적지 마세요.'),
              if (baseline.status == 'hidden')
                const Notice('숨겨진 글이에요. 수정해도 다시 공개되지 않아요.'),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final value in CommunityCategory.values)
                    ChoiceChip(
                      label: Text(value.label),
                      selected: category == value,
                      onSelected: busy
                          ? null
                          : (_) => setState(() => category = value),
                    ),
                ],
              ),
              TextFormField(
                key: const Key('community-edit-title'),
                controller: title,
                readOnly: busy,
                maxLength: 60,
                decoration: const InputDecoration(labelText: '제목'),
                onChanged: (_) => setState(() {}),
                validator: (value) => _validate(value, 60),
              ),
              TextFormField(
                key: const Key('community-edit-body'),
                controller: body,
                readOnly: busy,
                maxLength: 2000,
                minLines: 5,
                maxLines: 12,
                decoration: const InputDecoration(labelText: '이야기'),
                onChanged: (_) => setState(() {}),
                validator: (value) => _validate(value, 2000),
              ),
              if (error != null)
                Semantics(liveRegion: true, child: Text(error!)),
              if (needsCheck)
                OutlinedButton(
                  onPressed: busy ? null : _check,
                  child: const Text('게시된 글 확인하기'),
                ),
              if (latest case final current?) ...[
                const Text('현재 게시된 글'),
                Text(
                  '${current.category.label} · ${current.status == 'hidden' ? '숨김' : '공개 중'}',
                ),
                Text(current.title),
                SelectableText(current.body),
                OutlinedButton(
                  onPressed: busy ? null : () => _resolve(true),
                  child: const Text('내 수정 내용 유지하기'),
                ),
                OutlinedButton(
                  onPressed: busy ? null : () => _resolve(false),
                  child: const Text('최신 글로 바꾸기'),
                ),
              ],
              FilledButton(
                key: const Key('community-edit-save'),
                onPressed: busy || needsCheck || unavailable || !changed
                    ? null
                    : _save,
                child: Text(busy ? '확인하고 있어요…' : '수정 저장하기'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
