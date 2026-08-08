from aiogram.fsm.state import State, StatesGroup


class AddAccount(StatesGroup):
    credentials = State()
    auto = State()      # автоопределение формата данных
    username = State()  # имя аккаунта не найдено в данных
    qr_wait = State()   # ожидание подтверждения входа по QR


class AddBulk(StatesGroup):
    text = State()


class AccNote(StatesGroup):
    text = State()


class AccTags(StatesGroup):
    text = State()


class AccGroup(StatesGroup):
    text = State()


class AccSearch(StatesGroup):
    text = State()


class AddProxy(StatesGroup):
    text = State()


class SetTimezone(StatesGroup):
    text = State()


class SetMetricOffsets(StatesGroup):
    text = State()


class AddTemplate(StatesGroup):
    text = State()


class EditTemplate(StatesGroup):
    text = State()


class AddHashtagSet(StatesGroup):
    text = State()


class AddCombo(StatesGroup):
    text = State()


class AddPreset(StatesGroup):
    text = State()


class ImportData(StatesGroup):
    text = State()


class GlobalSearch(StatesGroup):
    text = State()


class Upload(StatesGroup):
    accounts = State()
    video = State()
    description = State()
    hashtags = State()
    sound = State()
    time = State()


class CycleWizard(StatesGroup):
    name = State()
    accounts = State()
    videos = State()
    descriptions = State()
    hashtags = State()
    schedule = State()
    limit = State()


class CycleAddVideos(StatesGroup):
    videos = State()


class SaveCycleTemplate(StatesGroup):
    name = State()


class EditCycleTimes(StatesGroup):
    text = State()


class CycleFromTemplate(StatesGroup):
    name = State()


class QueueAdd(StatesGroup):
    video = State()
    account = State()
    time = State()
