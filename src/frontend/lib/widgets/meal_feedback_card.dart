import 'package:flutter/material.dart';
import 'package:flutter_svg/flutter_svg.dart';
import '../services/meal_feedback.dart';

class MealFeedbackCard extends StatelessWidget {
  const MealFeedbackCard({required this.feedback, this.mealId, super.key});
  final MealFeedback feedback;
  final String? mealId;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: feedback,
    builder: (context, _) {
      if (feedback.mealId == null ||
          (mealId != null && feedback.mealId != mealId)) {
        return const SizedBox.shrink();
      }
      return Semantics(
        liveRegion: true,
        child: Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SvgPicture.asset(
                  'assets/images/characters/bapsim.svg',
                  width: 64,
                  height: 80,
                  excludeFromSemantics: true,
                ),
                const SizedBox(width: 12),
                const Expanded(
                  child: Text(
                    '식사를 기록했어요!\n오늘도 나를 챙기는 한 걸음이에요.',
                    style: TextStyle(fontSize: 18, height: 1.5),
                  ),
                ),
                IconButton(
                  onPressed: feedback.dismiss,
                  tooltip: '응원 닫기',
                  icon: const Icon(Icons.close),
                ),
              ],
            ),
          ),
        ),
      );
    },
  );
}
