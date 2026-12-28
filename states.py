from aiogram.fsm.state import State, StatesGroup


class CreateQuizStates(StatesGroup):
    # @QuizBot-style manual creation flow
    waiting_title = State()
    waiting_description = State()
    adding_questions = State()
    # Manual text-entry sub-flow inside quiz creation
    manual_question_text = State()
    manual_options = State()
    manual_correct = State()
    manual_explanation = State()
    # Post-creation configuration
    choosing_question_count = State()
    waiting_custom_count = State()
    choosing_time_limit = State()


class FileImportStates(StatesGroup):
    waiting_file = State()
    choosing_count = State()
    waiting_custom_count = State()
    waiting_title = State()
    waiting_description = State()
    choosing_time_limit = State()


class EditQuizStates(StatesGroup):
    waiting_custom_count = State()
    waiting_bulk_text = State()
