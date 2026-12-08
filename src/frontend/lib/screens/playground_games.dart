import '../services/usage_recorder.dart';
import 'package:flutter/material.dart';

import '../theme.dart';

class NumberOrderGame extends StatefulWidget {
  const NumberOrderGame({super.key});

  @override
  State<NumberOrderGame> createState() => _NumberOrderGameState();
}

class _NumberOrderGameState extends State<NumberOrderGame> {
  late List<int> numbers;
  int nextNumber = 1;
  String? hint;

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
    numbers = List.generate(9, (index) => index + 1)..shuffle();
    nextNumber = 1;
    hint = null;
  }

  void choose(int number) {
    if (number < nextNumber || nextNumber > numbers.length) return;
    setState(() {
      if (number == nextNumber) {
        nextNumber++;
        if (nextNumber > numbers.length) {
          UsageRecorder.current?.record(
            'game_completed',
            'playground',
            action: 'complete',
          );
        }
        hint = null;
      } else {
        hint = '$nextNumber부터 찾아볼까요? 천천히 눌러 주세요.';
      }
    });
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('숫자 순서대로 누르기')),
    body: ListView(
      key: const Key('number-game-scroll'),
      padding: const EdgeInsets.all(20),
      children: [
        if (nextNumber > numbers.length)
          _GameFinished(
            message: '1부터 9까지 모두 찾았어요!',
            detail: '차근차근 잘하셨어요.',
            onRestart: () => setState(reset),
          )
        else ...[
          Text(
            '1부터 9까지 순서대로 눌러 주세요.',
            style: Theme.of(context).textTheme.titleLarge,
          ),
          const SizedBox(height: 8),
          const Text('시간 제한 없이 천천히 즐겨요.'),
          const SizedBox(height: 20),
          Semantics(
            liveRegion: true,
            child: Text(
              '다음 숫자 $nextNumber',
              style: Theme.of(context).textTheme.headlineLarge,
            ),
          ),
          Text('찾은 숫자 ${nextNumber - 1} / 9'),
          const SizedBox(height: 16),
          LayoutBuilder(
            builder: (context, constraints) => Wrap(
              spacing: 12,
              runSpacing: 12,
              children: [
                for (final number in numbers)
                  SizedBox(
                    width: (constraints.maxWidth - 24) / 3,
                    child: OutlinedButton(
                      key: Key('number-$number'),
                      style: OutlinedButton.styleFrom(
                        padding: const EdgeInsets.symmetric(vertical: 18),
                        foregroundColor: blue,
                        disabledForegroundColor: green,
                        backgroundColor: number < nextNumber
                            ? const Color(0xFFE4EEDC)
                            : Colors.white,
                      ),
                      onPressed: number < nextNumber
                          ? null
                          : () => choose(number),
                      child: Semantics(
                        label: number < nextNumber
                            ? '$number, 찾았어요'
                            : '$number',
                        excludeSemantics: true,
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              '$number',
                              style: const TextStyle(
                                fontSize: 30,
                                fontWeight: FontWeight.w800,
                              ),
                            ),
                            if (number < nextNumber)
                              const Icon(Icons.check_rounded, size: 20),
                          ],
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
          if (hint != null) ...[
            const SizedBox(height: 16),
            Semantics(liveRegion: true, child: Text(hint!)),
          ],
          const SizedBox(height: 24),
          OutlinedButton(
            onPressed: () => setState(reset),
            child: const Text('새로 시작하기'),
          ),
        ],
      ],
    ),
  );
}

const _proverbs = [
  (
    beginning: '가는 말이 고와야',
    ending: '오는 말이 곱다',
    others: ['등잔 밑이 어둡다', '백지장도 맞들면 낫다'],
    meaning: '내가 먼저 좋은 말로 대하면 상대도 좋은 말로 답한다는 뜻이에요.',
  ),
  (
    beginning: '낮말은 새가 듣고',
    ending: '밤말은 쥐가 듣는다',
    others: ['고생 끝에 낙이 온다', '시작이 반이다'],
    meaning: '누가 들을지 모르니 언제나 말을 조심하라는 뜻이에요.',
  ),
  (
    beginning: '천 리 길도',
    ending: '한 걸음부터',
    others: ['그림의 떡', '티끌 모아 태산'],
    meaning: '큰일도 작은 시작부터 차근차근 해 나간다는 뜻이에요.',
  ),
  (
    beginning: '호랑이도',
    ending: '제 말 하면 온다',
    others: ['돌다리도 두들겨 보고 건너라', '하늘의 별 따기'],
    meaning: '어떤 사람 이야기를 하는데 마침 그 사람이 나타날 때 쓰는 말이에요.',
  ),
  (
    beginning: '세 살 버릇',
    ending: '여든까지 간다',
    others: ['금강산도 식후경', '아는 길도 물어 가라'],
    meaning: '어릴 때 생긴 습관은 오래 이어지기 쉽다는 뜻이에요.',
  ),
  (
    beginning: '콩 심은 데 콩 나고',
    ending: '팥 심은 데 팥 난다',
    others: ['구슬이 서 말이라도 꿰어야 보배', '웃는 얼굴에 침 못 뱉는다'],
    meaning: '어떤 일을 하느냐에 따라 그에 맞는 결과가 생긴다는 뜻이에요.',
  ),
  (
    beginning: '발 없는 말이',
    ending: '천 리 간다',
    others: ['소 잃고 외양간 고친다', '작은 고추가 맵다'],
    meaning: '소문이나 이야기는 멀리까지 빠르게 퍼진다는 뜻이에요.',
  ),
  (
    beginning: '우물 안',
    ending: '개구리',
    others: ['누워서 떡 먹기', '원숭이도 나무에서 떨어진다'],
    meaning: '자신이 아는 좁은 세상만 알고 더 넓은 세상을 모를 때 쓰는 말이에요.',
  ),
];

class ProverbGame extends StatefulWidget {
  const ProverbGame({super.key});

  @override
  State<ProverbGame> createState() => _ProverbGameState();
}

class _ProverbGameState extends State<ProverbGame> {
  final scrollController = ScrollController();
  late List<
    ({String beginning, String ending, List<String> others, String meaning})
  >
  questions;
  late List<String> options;
  int questionIndex = 0;
  int score = 0;
  String? selected;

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
    questions = [..._proverbs]..shuffle();
    questions = questions.take(5).toList();
    questionIndex = 0;
    score = 0;
    prepareQuestion();
    if (scrollController.hasClients) scrollController.jumpTo(0);
  }

  @override
  void dispose() {
    scrollController.dispose();
    super.dispose();
  }

  void prepareQuestion() {
    selected = null;
    final question = questions[questionIndex];
    options = [question.ending, ...question.others]..shuffle();
  }

  void choose(String answer) {
    if (selected != null || questionIndex >= questions.length) return;
    setState(() {
      selected = answer;
      if (answer == questions[questionIndex].ending) score++;
    });
  }

  void next() {
    if (selected == null || questionIndex >= questions.length) return;
    setState(() {
      questionIndex++;
      if (questionIndex == questions.length) {
        UsageRecorder.current?.record(
          'game_completed',
          'playground',
          action: 'complete',
        );
      }
      if (questionIndex < questions.length) prepareQuestion();
    });
    scrollController.jumpTo(0);
  }

  @override
  Widget build(BuildContext context) {
    final finished = questionIndex == questions.length;
    final question = finished ? null : questions[questionIndex];
    return Scaffold(
      appBar: AppBar(title: const Text('속담 이어 맞히기')),
      body: ListView(
        key: const Key('proverb-game-scroll'),
        controller: scrollController,
        padding: const EdgeInsets.all(20),
        children: [
          if (finished)
            _GameFinished(
              message: '속담 다섯 개를 함께 떠올렸어요!',
              detail: '맞힌 속담 $score / ${questions.length}개',
              onRestart: () => setState(reset),
            )
          else ...[
            Text('${questionIndex + 1} / ${questions.length} 문제'),
            const SizedBox(height: 8),
            const Text('뒤에 이어질 말을 골라 주세요.'),
            const SizedBox(height: 20),
            Text(
              question!.beginning,
              key: const Key('proverb-question'),
              style: Theme.of(context).textTheme.headlineLarge,
            ),
            const SizedBox(height: 20),
            for (var index = 0; index < options.length; index++)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: OutlinedButton(
                  key: Key('proverb-option-$index'),
                  style: OutlinedButton.styleFrom(
                    padding: const EdgeInsets.all(16),
                    alignment: Alignment.centerLeft,
                    disabledForegroundColor: ink,
                    backgroundColor:
                        selected != null && options[index] == question.ending
                        ? const Color(0xFFE4EEDC)
                        : Colors.white,
                  ),
                  onPressed: selected == null
                      ? () => choose(options[index])
                      : null,
                  child: Text(options[index]),
                ),
              ),
            if (selected != null) ...[
              const SizedBox(height: 8),
              Semantics(
                liveRegion: true,
                child: Text(
                  selected == question.ending
                      ? '정답이에요!'
                      : '정답은 ‘${question.ending}’예요.',
                  style: Theme.of(context).textTheme.titleLarge,
                ),
              ),
              const SizedBox(height: 8),
              Text(question.meaning),
              const SizedBox(height: 24),
              FilledButton(
                key: const Key('proverb-next'),
                onPressed: next,
                child: Text(
                  questionIndex == questions.length - 1 ? '결과 보기' : '다음 문제',
                ),
              ),
            ],
          ],
        ],
      ),
    );
  }
}

class GroceryMemoryGame extends StatefulWidget {
  const GroceryMemoryGame({super.key});

  @override
  State<GroceryMemoryGame> createState() => _GroceryMemoryGameState();
}

class _GroceryMemoryGameState extends State<GroceryMemoryGame> {
  static const _foods = ['사과', '달걀', '감자', '두부', '우유', '당근', '배추', '바나나'];
  late List<String> _options;
  late Set<String> _target;
  final _found = <String>{};
  var _round = 1;
  var _remembering = true;
  var _mistake = false;

  @override
  void initState() {
    super.initState();
    _prepareRound();
  }

  void _prepareRound() {
    _options = (List.of(_foods)..shuffle()).take(6).toList();
    _target = _options.take(_round == 1 ? 2 : 3).toSet();
    _options.shuffle();
    _found.clear();
    _remembering = true;
    _mistake = false;
  }

  @override
  Widget build(BuildContext context) {
    final complete = _found.length == _target.length;
    return Scaffold(
      appBar: AppBar(title: const Text('장보기 기억')),
      body: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          if (complete && _round == 3)
            _GameFinished(
              message: '장보기 목록을 모두 기억했어요!',
              detail: '세 번의 장보기를 마쳤어요.',
              onRestart: () => setState(() {
                _round = 1;
                _prepareRound();
              }),
            )
          else ...[
            Text('장보기 $_round / 3'),
            const SizedBox(height: 12),
            Text(
              _remembering ? '살 물건을 기억해 보세요' : '아까 본 물건을 골라 보세요',
              style: Theme.of(context).textTheme.titleLarge,
            ),
            const SizedBox(height: 12),
            if (_remembering) ...[
              for (final food in _target)
                Text(food, style: Theme.of(context).textTheme.headlineSmall),
              const SizedBox(height: 16),
              FilledButton(
                onPressed: () => setState(() => _remembering = false),
                child: const Text('다 기억했어요'),
              ),
            ] else ...[
              Semantics(
                liveRegion: true,
                child: Text('찾은 물건 ${_found.length} / ${_target.length}'),
              ),
              if (_mistake) const Text('다른 물건이에요. 목록을 다시 볼 수 있어요.'),
              for (final food in _options)
                OutlinedButton.icon(
                  onPressed: complete || _found.contains(food)
                      ? null
                      : () => setState(() {
                          _mistake = !_target.contains(food);
                          if (!_mistake) _found.add(food);
                        }),
                  icon: Icon(
                    _found.contains(food)
                        ? Icons.check
                        : Icons.shopping_basket_outlined,
                  ),
                  label: Text(food),
                ),
              if (complete)
                FilledButton(
                  onPressed: () => setState(() {
                    _round++;
                    _prepareRound();
                  }),
                  child: const Text('다음 장보기'),
                )
              else
                TextButton(
                  onPressed: () => setState(() => _remembering = true),
                  child: const Text('목록 다시 보기'),
                ),
            ],
          ],
        ],
      ),
    );
  }
}

class OddPictureGame extends StatefulWidget {
  const OddPictureGame({super.key});

  @override
  State<OddPictureGame> createState() => _OddPictureGameState();
}

class _OddPictureGameState extends State<OddPictureGame> {
  static const _pictures = [
    (icon: Icons.umbrella, label: '우산'),
    (icon: Icons.local_cafe, label: '찻잔'),
    (icon: Icons.access_time, label: '시계'),
    (icon: Icons.directions_bus, label: '버스'),
    (icon: Icons.local_florist, label: '꽃'),
    (icon: Icons.local_phone, label: '전화기'),
  ];
  late List<int> _tiles;
  late int _different;
  var _round = 0;
  var _found = false;
  var _mistake = false;

  @override
  void initState() {
    super.initState();
    _prepareRound();
  }

  void _prepareRound() {
    final pair = List.generate(_pictures.length, (index) => index)..shuffle();
    _different = pair[0];
    _tiles = [_different, ...List.filled(_round < 2 ? 5 : 8, pair[1])]
      ..shuffle();
    _found = false;
    _mistake = false;
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('다른 그림 찾기')),
    body: ListView(
      padding: const EdgeInsets.all(20),
      children: [
        if (_round == 4)
          _GameFinished(
            message: '다른 그림을 모두 찾았어요!',
            detail: '네 문제를 마쳤어요.',
            onRestart: () => setState(() {
              _round = 0;
              _prepareRound();
            }),
          )
        else ...[
          Text('문제 ${_round + 1} / 4'),
          const SizedBox(height: 12),
          Text(
            '다른 그림 하나를 찾아보세요',
            style: Theme.of(context).textTheme.titleLarge,
          ),
          const SizedBox(height: 16),
          LayoutBuilder(
            builder: (context, constraints) => Wrap(
              spacing: 10,
              runSpacing: 10,
              children: [
                for (var index = 0; index < _tiles.length; index++)
                  SizedBox(
                    width: (constraints.maxWidth - 20) / 3,
                    height: 72,
                    child: OutlinedButton(
                      key: ValueKey('odd-tile-$index'),
                      onPressed: _found
                          ? null
                          : () => setState(() {
                              _found = _tiles[index] == _different;
                              _mistake = !_found;
                            }),
                      child: Icon(
                        _pictures[_tiles[index]].icon,
                        size: 34,
                        semanticLabel: _pictures[_tiles[index]].label,
                        color: _found && _tiles[index] == _different
                            ? green
                            : blue,
                      ),
                    ),
                  ),
              ],
            ),
          ),
          if (_mistake) const Text('같은 그림이에요. 다른 그림을 찾아보세요.'),
          if (_found) ...[
            const SizedBox(height: 12),
            const Text('찾았어요!'),
            FilledButton(
              onPressed: () => setState(() {
                _round++;
                if (_round < 4) _prepareRound();
              }),
              child: Text(_round == 3 ? '마치기' : '다음 문제'),
            ),
          ],
        ],
      ],
    ),
  );
}

class EverydayOrderGame extends StatefulWidget {
  const EverydayOrderGame({super.key});

  @override
  State<EverydayOrderGame> createState() => _EverydayOrderGameState();
}

class _EverydayOrderGameState extends State<EverydayOrderGame> {
  static const _activities = [
    (title: '편지 보내기', steps: ['편지지에 글 쓰기', '편지를 봉투에 넣기', '우표를 붙인 봉투를 우체통에 넣기']),
    (
      title: '기념사진 인화하기',
      steps: ['기념사진 찍기', '찍은 사진을 골라 인화하기', '인화한 사진을 앨범에 넣기'],
    ),
    (title: '콩나물 기르기', steps: ['콩을 물에 불리기', '싹이 자라도록 물 주기', '다 자란 콩나물을 거두기']),
  ];
  late List<int> _options;
  var _round = 0;
  var _next = 0;
  var _mistake = false;

  @override
  void initState() {
    super.initState();
    _prepareRound();
  }

  void _prepareRound() {
    _options = List.generate(_activities[_round].steps.length, (index) => index)
      ..shuffle();
    _next = 0;
    _mistake = false;
  }

  @override
  Widget build(BuildContext context) {
    final done = _round == _activities.length;
    final activity = done ? null : _activities[_round];
    return Scaffold(
      appBar: AppBar(title: const Text('생활 순서 맞추기')),
      body: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          if (activity == null)
            _GameFinished(
              message: '생활 순서를 모두 맞췄어요!',
              detail: '세 가지 활동을 차근차근 마쳤어요.',
              onRestart: () => setState(() {
                _round = 0;
                _prepareRound();
              }),
            )
          else ...[
            Text('문제 ${_round + 1} / ${_activities.length}'),
            Text(
              activity.title,
              style: Theme.of(context).textTheme.headlineSmall,
            ),
            const SizedBox(height: 10),
            const Text('먼저 해야 할 일부터 하나씩 골라 보세요.'),
            for (var index = 0; index < _next; index++)
              Text('${index + 1}. ${activity.steps[index]}'),
            const SizedBox(height: 14),
            for (final index in _options.where((index) => index >= _next))
              OutlinedButton(
                onPressed: () => setState(() {
                  _mistake = index != _next;
                  if (!_mistake) _next++;
                }),
                child: Text(activity.steps[index]),
              ),
            if (_mistake) const Text('그 전에 할 일이 있어요. 다시 골라 보세요.'),
            if (_next == activity.steps.length)
              FilledButton(
                onPressed: () => setState(() {
                  _round++;
                  if (_round < _activities.length) _prepareRound();
                }),
                child: Text(_round + 1 == _activities.length ? '마치기' : '다음 문제'),
              ),
          ],
        ],
      ),
    );
  }
}

class _GameFinished extends StatelessWidget {
  const _GameFinished({
    required this.message,
    required this.detail,
    required this.onRestart,
  });

  final String message;
  final String detail;
  final VoidCallback onRestart;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      const Icon(Icons.celebration_outlined, size: 64, color: green),
      const SizedBox(height: 20),
      Semantics(
        liveRegion: true,
        child: Text(
          message,
          textAlign: TextAlign.center,
          style: Theme.of(context).textTheme.headlineSmall,
        ),
      ),
      const SizedBox(height: 12),
      Text(detail, textAlign: TextAlign.center),
      const SizedBox(height: 28),
      FilledButton(onPressed: onRestart, child: const Text('다시 하기')),
      const SizedBox(height: 12),
      OutlinedButton(
        onPressed: () => Navigator.of(context).pop(),
        child: const Text('놀이터로 돌아가기'),
      ),
    ],
  );
}
