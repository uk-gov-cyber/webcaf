(function () {
  'use strict';

  /**
   * Initialise the step-by-step navigation for a navigation element.
   * Go through each stel (js-step) element and the the initial arrow
   * directions based on what is selected. Also, sets up the show all button.
   * @param {HTMLElement} nav The navigation element.
   */
  function initStepNav(nav) {
    const steps = Array.from(nav.querySelectorAll('.js-step'));
    const controls = nav.querySelector('.app-step-nav__controls');
    const showText = nav.dataset.showText || '';
    const hideText = nav.dataset.hideText || '';
    const showAllText = nav.dataset.showAllText || '';
    const hideAllText = nav.dataset.hideAllText || '';
    let showAllButton;

    if (!steps.length || !controls) {
      return;
    }

    /**
     * Set the correct chevron based on the current state of the step
     * @param step
     * @param isShown
     */
    function setStepShown(step, isShown) {
      const panel = step.querySelector('.js-panel');
      const button = step.querySelector('.js-step-title-button');

      step.classList.toggle('step-is-shown', isShown);
      panel.classList.toggle('js-hidden', !isShown);
      button.setAttribute('aria-expanded', String(isShown));
      step.querySelector('.js-toggle-link-text').textContent = isShown ? hideText : showText;
      step.querySelector('.js-toggle-link-icon')
        .classList.toggle('app-step-nav__chevron--down', !isShown);
    }

    /**
     * Handle the state of the show all button
     */
    function updateShowAllButton() {
      const allShown = steps.every(function (step) {
        return step.classList.contains('step-is-shown');
      });

      showAllButton.setAttribute('aria-expanded', String(allShown));
      showAllButton.querySelector('.js-step-controls-button-text').textContent = allShown ? hideAllText : showAllText;
      showAllButton.querySelector('.js-step-controls-button-icon')
        .classList.toggle('app-step-nav__chevron--down', !allShown);
    }

    // Go through each stap and handle the state
    steps.forEach(function (step) {
      const button = step.querySelector('.js-step-title-button');
      const isShown = step.classList.contains('step-is-shown');
      setStepShown(step, isShown);

      button.addEventListener('click', function () {
        setStepShown(step, !step.classList.contains('step-is-shown'));
        updateShowAllButton();
      });
    });

    showAllButton = document.createElement('button');
    showAllButton.className = 'app-step-nav__button app-step-nav__button--controls';
    showAllButton.type = 'button';
    showAllButton.setAttribute('aria-controls', steps.map(function (step) {
      return step.querySelector('.js-panel').id;
    }).join(' '));
    showAllButton.innerHTML = '<span class="app-step-nav__chevron app-step-nav__chevron--down js-step-controls-button-icon"></span>' + '<span class="app-step-nav__button-text app-step-nav__button-text--all js-step-controls-button-text"></span>';

    showAllButton.addEventListener('click', function () {
      const showAll = steps.some(function (step) {
        return !step.classList.contains('step-is-shown');
      });

      steps.forEach(function (step) {
        setStepShown(step, showAll);
      });
      updateShowAllButton();
    });

    controls.appendChild(showAllButton);
    updateShowAllButton();
    nav.classList.add('app-step-nav--active');
  }

  function init() {
    document.querySelectorAll('#step-by-step-navigation').forEach(initStepNav);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
