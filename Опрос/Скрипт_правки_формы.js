// Доделка фотоопроса: убрать пустой раздел в конце формы и исправить вступление.
function fixSurvey() {
  const form = FormApp.openById('13D1hLgq1_cm0U8tex-LzkUm8pEoF1rVyMFserzAVJHA');
  let items = form.getItems();
  while (items.length > 0 && items[items.length - 1].getType() === FormApp.ItemType.PAGE_BREAK) {
    form.deleteItem(items.length - 1);
    items = form.getItems();
  }
  form.setDescription(form.getDescription().replace('25 фотографии', '25 фотографий'));
  form.setShuffleQuestions(true);
  Logger.log('Готово');
}
