(function () {
  function syncSectionVisibility() {
    var roleSelect = document.getElementById('id_role');
    var sectionInput = document.getElementById('id_section');
    if (!roleSelect || !sectionInput) return;

    var sectionRow = sectionInput.closest('.form-row, .field-section');
    var isProfessor = roleSelect.value === 'PROFESSOR';

    if (isProfessor) {
      sectionInput.value = '';
      sectionInput.required = false;
      sectionInput.removeAttribute('required');
      if (sectionRow) sectionRow.style.display = 'none';
    } else {
      if (sectionRow) sectionRow.style.display = '';
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    syncSectionVisibility();
    var roleSelect = document.getElementById('id_role');
    if (roleSelect) {
      roleSelect.addEventListener('change', syncSectionVisibility);
    }
  });
})();
