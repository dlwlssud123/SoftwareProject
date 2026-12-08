import '../services/usage_recorder.dart';
import 'dart:async';
import 'package:flutter/material.dart';
import '../theme.dart';
import '../widgets/common.dart';
import 'playground_games.dart';
import '../data/topic_api.dart';
import '../models/topic_request.dart';
import '../services/settings.dart';
import 'topic_screens.dart';
import '../data/community_api.dart';
import 'community_screens.dart';
import '../data/health_video_api.dart';
import 'health_video_screens.dart';

class ContentScreen extends StatefulWidget {
  const ContentScreen({
    required this.settings,
    this.topicApi,
    this.communityApi,
    this.healthVideoApi,
    super.key,
  });
  final AppSettings settings;
  final TopicApi? topicApi;
  final CommunityApi? communityApi;
  final HealthVideoApi? healthVideoApi;
  @override
  State<ContentScreen> createState() => _ContentScreenState();
}

class _ContentScreenState extends State<ContentScreen> {
  int selected = 0;
  bool get showVideos => selected == 1;
  static const play = [
    (
      title: '추억의 풍경을 만나요',
      category: '그때 그 시절',
      query: '한국 옛날 풍경 추억',
      icon: Icons.photo_album_outlined,
      color: Color(0xFFFAEACF),
    ),
    (
      title: '집에서 시작하는 작은 취미',
      category: '소소한 취미',
      query: '시니어 쉬운 취미 종이접기',
      icon: Icons.palette_outlined,
      color: Color(0xFFE5EDF5),
    ),
    (
      title: '좋아하는 노래를 불러요',
      category: '노래교실',
      query: '시니어 노래교실',
      icon: Icons.music_note_outlined,
      color: Color(0xFFF7E4DA),
    ),
    (
      title: '천천히 배우는 바둑',
      category: '바둑·장기',
      query: '바둑 기초 배우기',
      icon: Icons.sports_esports_outlined,
      color: Color(0xFFE4EEDC),
    ),
    (
      title: '화면으로 떠나는 여행',
      category: '여행·명소',
      query: '한국 아름다운 여행지 영상',
      icon: Icons.landscape_outlined,
      color: Color(0xFFE5EDF5),
    ),
    (
      title: '귀여운 동물과 쉬어가요',
      category: '반려동물',
      query: '귀여운 반려동물 영상',
      icon: Icons.pets_outlined,
      color: Color(0xFFFAEACF),
    ),
  ];

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 10, 16, 16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text('게임과 영상을 즐기고, 이웃과 이야기를 나눠요.'),
              const SizedBox(height: 12),
              IntrinsicHeight(
                child: Row(
                  children: [
                    for (var index = 0; index < 3; index++)
                      Expanded(
                        child: Padding(
                          padding: EdgeInsets.only(right: index == 2 ? 0 : 6),
                          child: Semantics(
                            selected: selected == index,
                            child: OutlinedButton(
                              key: Key(
                                [
                                  'playground-games',
                                  'playground-videos',
                                  'playground-community',
                                ][index],
                              ),
                              style: OutlinedButton.styleFrom(
                                minimumSize: const Size(48, 60),
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 8,
                                  vertical: 14,
                                ),
                                foregroundColor: selected == index
                                    ? Colors.white
                                    : blue,
                                backgroundColor: selected == index
                                    ? blue
                                    : Colors.white,
                                side: BorderSide(
                                  color: selected == index ? blue : line,
                                ),
                              ),
                              onPressed: () {
                                if (selected != index) {
                                  UsageRecorder.current?.record(
                                    'screen_view',
                                    [
                                      'playground',
                                      'shorts',
                                      'community',
                                    ][index],
                                  );
                                }
                                setState(() => selected = index);
                              },
                              child: Text(
                                ['게임하기', '영상 보기', '이웃 이야기'][index],
                                textAlign: TextAlign.center,
                              ),
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ],
          ),
        ),
        Expanded(
          child: selected == 2
              ? widget.communityApi == null
                    ? const Padding(
                        padding: EdgeInsets.all(24),
                        child: Text('서버에 연결하면 이웃 이야기를 나눌 수 있어요.'),
                      )
                    : CommunityScreen(
                        api: widget.communityApi!,
                        settings: widget.settings,
                      )
              : ListView(
                  key: ValueKey(showVideos),
                  padding: const EdgeInsets.fromLTRB(16, 10, 16, 24),
                  children: [
                    if (!showVideos) ...[
                      const Notice(
                        '시간 제한 없이 천천히 해 보세요.',
                        icon: Icons.sports_esports_outlined,
                        color: blue,
                      ),
                      const SizedBox(height: 18),
                      ServiceGrid(
                        children: [
                          ServiceButton(
                            title: '두뇌체조',
                            subtitle: '같은 그림을 찾아보세요',
                            icon: Icons.grid_view_rounded,
                            background: const Color(0xFFE4EEDC),
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => const MemoryGame(),
                              ),
                            ),
                          ),
                          ServiceButton(
                            key: const Key('number-game-start'),
                            title: '숫자 놀이',
                            subtitle: '1부터 9까지 순서대로 눌러요',
                            icon: Icons.touch_app_outlined,
                            background: const Color(0xFFE5EDF5),
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => const NumberOrderGame(),
                              ),
                            ),
                          ),
                          ServiceButton(
                            key: const Key('proverb-game-start'),
                            title: '속담 퀴즈',
                            subtitle: '익숙한 속담을 이어 맞혀요',
                            icon: Icons.chat_bubble_outline_rounded,
                            background: const Color(0xFFFAEACF),
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => const ProverbGame(),
                              ),
                            ),
                          ),
                          ServiceButton(
                            key: const Key('grocery-memory-start'),
                            title: '장보기 기억',
                            subtitle: '아까 본 장보기 물건을 골라요',
                            icon: Icons.shopping_basket_outlined,
                            background: const Color(0xFFE4EEDC),
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => const GroceryMemoryGame(),
                              ),
                            ),
                          ),
                          ServiceButton(
                            key: const Key('odd-picture-start'),
                            title: '다른 그림 찾기',
                            subtitle: '무리 속 다른 그림 하나를 찾아요',
                            icon: Icons.search_rounded,
                            background: const Color(0xFFE5EDF5),
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => const OddPictureGame(),
                              ),
                            ),
                          ),
                          ServiceButton(
                            key: const Key('everyday-order-start'),
                            title: '생활 순서 맞추기',
                            subtitle: '익숙한 일의 순서를 맞춰요',
                            icon: Icons.format_list_numbered_rounded,
                            background: const Color(0xFFFAEACF),
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => const EverydayOrderGame(),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ] else ...[
                      const SectionTitle('건강쇼츠'),
                      if (widget.healthVideoApi case final api?)
                        HealthVideoCatalog(api: api, settings: widget.settings)
                      else
                        const Notice('건강 영상 목록은 서버 연결 후 이용할 수 있어요.'),
                      const SectionTitle('영상으로 즐기는 취미'),
                      ServiceGrid(
                        children: [
                          for (final item in play)
                            ServiceButton(
                              title: item.category,
                              subtitle: item.title,
                              icon: item.icon,
                              background: item.color,
                              onTap: () => openLink(
                                context,
                                Uri.https('www.youtube.com', '/results', {
                                  'search_query': item.query,
                                }),
                              ),
                            ),
                        ],
                      ),
                      const SizedBox(height: 22),
                      OutlinedButton.icon(
                        onPressed: widget.topicApi == null
                            ? null
                            : () => Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) => TopicRequestsScreen(
                                    api: widget.topicApi!,
                                    settings: widget.settings,
                                    initialKind: TopicKind.video,
                                  ),
                                ),
                              ),
                        icon: const Icon(Icons.edit_note_rounded),
                        label: const Text('보고 싶은 주제 요청 · 내역'),
                      ),
                      if (widget.topicApi == null)
                        const Text(
                          '주제 요청은 서버 연결 후 이용할 수 있어요.',
                          style: TextStyle(fontSize: 14, color: muted),
                        ),
                      const SizedBox(height: 12),
                      const Text(
                        '건강 영상은 확인한 목록에서 재생하고, 취미 영상은 YouTube 검색으로 연결돼요.',
                        style: TextStyle(fontSize: 14, color: muted),
                      ),
                    ],
                  ],
                ),
        ),
      ],
    );
  }
}

class MemoryGame extends StatefulWidget {
  const MemoryGame({super.key});
  @override
  State<MemoryGame> createState() => _MemoryGameState();
}

class _MemoryGameState extends State<MemoryGame> {
  List<String> cards = [];
  final opened = <int>[];
  final matched = <int>{};
  int attempts = 0;
  Timer? timer;
  @override
  void initState() {
    super.initState();
    reset();
  }

  void reset() {
    UsageRecorder.current?.record(
      'game_started',
      'playground',
      action: 'start',
    );
    timer?.cancel();
    cards = ['🌷', '🌷', '🍊', '🍊', '🐱', '🐱', '🌳', '🌳']..shuffle();
    opened.clear();
    matched.clear();
    attempts = 0;
  }

  void flip(int index) {
    if (opened.length == 2 ||
        opened.contains(index) ||
        matched.contains(index)) {
      return;
    }
    setState(() {
      opened.add(index);
      if (opened.length == 2) {
        attempts++;
        if (cards[opened[0]] == cards[opened[1]]) {
          matched.addAll(opened);
          if (matched.length == cards.length) {
            UsageRecorder.current?.record(
              'game_completed',
              'playground',
              action: 'complete',
            );
          }
          opened.clear();
        } else {
          timer = Timer(const Duration(milliseconds: 1100), () {
            if (mounted) setState(opened.clear);
          });
        }
      }
    });
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('같은 그림 찾기')),
    body: ListView(
      padding: const EdgeInsets.all(24),
      children: [
        Text(
          matched.length == 8 ? '모두 찾았어요! 잘하셨어요.' : '같은 그림 두 장을 찾아요.',
          style: Theme.of(context).textTheme.headlineSmall,
        ),
        const SizedBox(height: 12),
        Text('찾은 그림 ${matched.length ~/ 2}쌍 / 4쌍 · 시도 $attempts번'),
        const SizedBox(height: 25),
        GridView.builder(
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          itemCount: cards.length,
          gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
            crossAxisCount: 2,
            crossAxisSpacing: 12,
            mainAxisSpacing: 12,
            childAspectRatio: 1.6,
          ),
          itemBuilder: (_, index) {
            final visible = opened.contains(index) || matched.contains(index);
            return Semantics(
              label: visible ? '그림 ${cards[index]}' : '${index + 1}번째 카드 뒤집기',
              button: true,
              child: Material(
                color: matched.contains(index)
                    ? const Color(0xFFDEECD9)
                    : visible
                    ? Colors.white
                    : green,
                borderRadius: BorderRadius.circular(18),
                child: InkWell(
                  borderRadius: BorderRadius.circular(18),
                  onTap: () => flip(index),
                  child: Center(
                    child: Text(
                      visible ? cards[index] : '?',
                      style: TextStyle(
                        fontSize: 36,
                        color: visible ? ink : Colors.white,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ),
              ),
            );
          },
        ),
        const SizedBox(height: 24),
        OutlinedButton(
          onPressed: () => setState(reset),
          child: const Text('새로 시작하기'),
        ),
      ],
    ),
  );
}
