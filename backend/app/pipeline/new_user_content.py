"""The opening choices for a member with no reports.

Help comes first and packages second: only someone who asks for a test is sent to
Packages. Goal messages are worded as general questions, because a personal food or
results question has no data to answer it and ends in a refusal.
"""

from __future__ import annotations

from app.contracts.new_user import (
    ExamplePart,
    ExampleResult,
    FindTest,
    Goal,
    GoalAnswer,
    Goals,
    NewUserContent,
    PackageChoice,
)


def _answers(*rows: tuple[str, str]) -> list[GoalAnswer]:
    return [GoalAnswer(label=label, message=message) for label, message in rows]


NEW_USER_CONTENT = NewUserContent(
    input_hint="Or ask me anything",
    find_test=FindTest(
        title="I'm looking for a test",
        description="I'll help you find where to start.",
        heading="Happy to help you choose.",
        question="What would you like to check?",
        choices=[
            PackageChoice(id="overall", label="My overall health", concern="General Health", ready_text="I'll open our packages with the ones for overall health first."),
            PackageChoice(id="energy", label="Low energy", concern="Energy & Fatigue", ready_text="I'll open our packages with the ones for energy first.", goal_id="energy"),
            PackageChoice(id="sleep", label="Sleep", concern="Sleep Issues", ready_text="I'll open our packages with the ones for sleep first.", goal_id="sleep"),
            PackageChoice(id="weight", label="Weight", concern="Weight Loss", ready_text="I'll open our packages with the ones for weight first.", goal_id="food"),
            PackageChoice(id="hair", label="Hair", concern="Hair Health", ready_text="I'll open our packages with the ones for hair first."),
            PackageChoice(id="allergies", label="Allergies", concern="Allergies", ready_text="I'll open our packages with the ones for allergies first."),
        ],
        unsure_label="I'm not sure, help me choose",
        type_hint="A doctor told you which test to take? Type its name below.",
        input_hint="Type a test name",
        ready_heading="Got it. Let's find your match.",
        steps=["Pick a package that suits you", "Give your sample", "I explain your results in simple words"],
        open_label="Explore packages",
        later_label="Not now, let's talk first",
        safety_note="Feeling very unwell right now? Please see a doctor first.",
    ),
    goals=Goals(
        title="What would you like to work on?",
        input_hint="Or tell me in your words",
        nudge_text="For now my answers are general. Your test results can make them personal.",
        nudge_label="Find a test",
        items=[
            Goal(
                id="sleep",
                label="Sleep better",
                said="I want to sleep better",
                heading="Good place to start.",
                question="One quick question, so I don't give you a long list. What is hardest for you?",
                answers=_answers(
                    ("Falling asleep", "I have trouble falling asleep. What can help?"),
                    ("Waking up at night", "I keep waking up at night. What can help?"),
                    ("Waking up tired", "I wake up tired even after sleeping. What can help?"),
                    ("My hours keep changing", "My sleep hours keep changing. How can I build a steady routine?"),
                ),
            ),
            Goal(
                id="energy",
                label="More energy",
                said="I want more energy",
                heading="Let's work on that.",
                question="When do you feel it most?",
                answers=_answers(
                    ("In the morning", "I feel tired when I wake up. What can help?"),
                    ("In the afternoon", "Why do people feel sleepy in the afternoon, and what can help?"),
                    ("All day", "I feel tired all day. What can help?"),
                    ("After sitting a lot", "I sit for most of the day. What are easy ways to move more?"),
                ),
            ),
            Goal(
                id="food",
                label="Eat better",
                said="I want to eat better",
                heading="Small changes work well.",
                question="Where would you like to start?",
                answers=_answers(
                    ("Easy breakfasts", "What are easy healthy breakfast ideas?"),
                    ("Healthy snacks", "What are some healthy snack ideas?"),
                    ("Meals at home", "What are easy ways to make healthy meals at home?"),
                    ("A balanced plate", "What does a balanced plate look like?"),
                ),
            ),
            Goal(
                id="stress",
                label="Less stress",
                said="I want less stress",
                heading="I'm glad you told me.",
                question="What would help you most right now?",
                answers=_answers(
                    ("Feeling calmer at work", "I feel stressed by work. What can help me feel calmer?"),
                    ("Switching off at night", "I can't switch off in the evening. What can help?"),
                    ("A quieter mind", "What can I do to calm a busy mind?"),
                    ("A quick way to relax", "What are some quick ways to relax?"),
                ),
            ),
        ],
    ),
    example=ExampleResult(
        title="Show me what you can do",
        description="See how I explain a blood test.",
        heading="From confusing to clear",
        badge="Example, not your result",
        report_label="A report says",
        marker_name="HbA1c",
        parts=[
            ExamplePart(title="What it means", text="Your average blood sugar over the last 2 to 3 months."),
            ExamplePart(title="How yours looks", text="I show if your number is in the healthy range."),
            ExamplePart(title="What you can do", text="I suggest small steps that fit your life."),
        ],
        test_label="Find a test for me",
        goal_label="Start with a goal instead",
    ),
)
