/**
 * Создаёт Google Форму фотоопроса «Как вы воспринимаете городские пространства?»
 * и таблицу для ответов.
 *
 * Как запустить:
 *   1. Откройте script.google.com → «Новый проект».
 *   2. Удалите всё в окне кода и вставьте этот файл целиком.
 *   3. Вверху выберите функцию createSurvey и нажмите «Выполнить».
 *   4. Разрешите доступ к Google Формам и Таблицам (окно «Требуется разрешение» →
 *      свой аккаунт → «Дополнительные настройки» → «Перейти к проекту» → «Разрешить»).
 *   5. Ссылки на форму и таблицу появятся внизу, в «Журнале выполнения».
 *
 * Фото в вопросы добавляются вручную: Google не даёт скрипту вставить картинку
 * внутрь вопроса, а отдельная картинка над вопросом при перемешивании отрывается от него.
 */

const N_PHOTOS = 24;

const TITLE = 'Как вы воспринимаете городские пространства?';

const DESCRIPTION =
  'Перед вами 24 фотографии мест Санкт-Петербурга. Представьте, что вы находитесь ' +
  'в каждом из них, и выберите вариант, который лучше всего описывает ваше впечатление. ' +
  'Правильных и неправильных ответов нет: важно первое впечатление, долго не раздумывайте.\n\n' +
  'Опрос анонимный и займёт около 4 минут.';

const CHOICES = [
  'Спокойное — ничего не отвлекает, взгляд отдыхает',
  'Интересное — есть на что посмотреть, хочется рассматривать',
  'Монотонное — скучно, не за что зацепиться',
  'Перегружающее — слишком много всего, утомляет',
];

const ABOUT_TITLE = 'Несколько вопросов о вас';

const ABOUT = [
  { title: 'Ваш возраст',
    choices: ['18–24', '25–34', '35–44', '45–59', '60 и старше'] },
  { title: 'Вы живёте в Санкт-Петербурге?',
    choices: ['Да', 'Нет, но бываю регулярно (учёба, работа)', 'Нет'] },
  { title: 'Как часто вы бываете на Васильевском острове?',
    choices: ['Живу там', 'Работаю или учусь там', 'Бываю иногда', 'Почти не бываю или не был(а)'] },
  { title: 'Связана ли ваша учёба или работа с архитектурой, урбанистикой или дизайном?',
    choices: ['Да', 'Нет'] },
];

const THANKS =
  'Спасибо! Ваши ответы помогут проверить метод оценки визуальной среды городских пространств.';

function createSurvey() {
  const form = FormApp.create(TITLE);
  form.setDescription(DESCRIPTION);

  // Раздел 1: 24 вопроса к фото. Номер в заголовке = номер файла (Фото_07.jpg → «Фото 07»),
  // он же даёт каждому вопросу свой столбец в таблице ответов.
  for (let i = 1; i <= N_PHOTOS; i++) {
    const n = String(i).padStart(2, '0');
    form.addMultipleChoiceItem()
      .setTitle('Фото ' + n + '. Каким вам кажется это место?')
      .setChoiceValues(CHOICES)   // порядок вариантов одинаковый во всех вопросах
      .setRequired(true);
  }

  // Раздел 2: вопросы о респонденте — после всех фото.
  form.addPageBreakItem().setTitle(ABOUT_TITLE);
  ABOUT.forEach(function (q) {
    form.addMultipleChoiceItem().setTitle(q.title).setChoiceValues(q.choices).setRequired(true);
  });

  // Настройки: порядок вопросов перемешивается внутри раздела, адреса почты не собираются,
  // входить в аккаунт Google не нужно.
  form.setShuffleQuestions(true);
  form.setProgressBar(true);
  form.setConfirmationMessage(THANKS);
  form.setShowLinkToRespondAgain(false);
  form.setAllowResponseEdits(false);
  form.setLimitOneResponsePerUser(false);
  trySet_('сбор адресов почты', function () { form.setCollectEmail(false); });
  trySet_('вход в аккаунт', function () { form.setRequireLogin(false); });

  // Таблица для ответов.
  const ss = SpreadsheetApp.create('Ответы — ' + TITLE);
  form.setDestination(FormApp.DestinationType.SPREADSHEET, ss.getId());

  Logger.log('Форма для редактирования: ' + form.getEditUrl());
  Logger.log('Ссылка для респондентов: ' + form.getPublishedUrl());
  Logger.log('Таблица ответов: ' + ss.getUrl());
}

function trySet_(what, fn) {
  try {
    fn();
  } catch (e) {
    Logger.log('Настройка «' + what + '» пропущена: ' + e.message);
  }
}
