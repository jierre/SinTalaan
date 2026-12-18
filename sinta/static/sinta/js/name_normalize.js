(function () {
  var ROMAN_NUMERALS = {
    II: true,
    III: true,
    IV: true,
    VI: true,
    VII: true,
    VIII: true,
    IX: true
  };

  function normalizeSegment(segment) {
    if (!segment || !/[A-Za-z]/.test(segment)) return segment;
    var upper = segment.toUpperCase();
    if (ROMAN_NUMERALS[upper]) return upper;
    if (segment === segment.toLowerCase() || segment === upper) {
      return segment.charAt(0).toUpperCase() + segment.slice(1).toLowerCase();
    }
    return segment.charAt(0).toUpperCase() + segment.slice(1);
  }

  function normalizeWord(word) {
    return word.split(/([-'])/).map(function (part) {
      return (part === '-' || part === "'") ? part : normalizeSegment(part);
    }).join('');
  }

  function normalizePersonName(value) {
    if (!value) return '';
    var collapsed = String(value).trim().replace(/\s+/g, ' ');
    if (!collapsed) return '';
    return collapsed.split(' ').map(normalizeWord).join(' ');
  }

  function applyToInput(input) {
    if (!input) return;
    var next = normalizePersonName(input.value);
    if (input.value !== next) {
      input.value = next;
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    var inputs = document.querySelectorAll('input[name="first_name"], input[name="last_name"]');
    var forms = [];
    for (var i = 0; i < inputs.length; i++) {
      (function (el) {
        el.addEventListener('blur', function () {
          applyToInput(el);
        });
        var form = el.form;
        if (form && forms.indexOf(form) === -1) {
          forms.push(form);
          form.addEventListener('submit', function () {
            var targets = form.querySelectorAll('input[name="first_name"], input[name="last_name"]');
            for (var j = 0; j < targets.length; j++) {
              applyToInput(targets[j]);
            }
          });
        }
      })(inputs[i]);
    }
  });
})();
