/**
 * Stepper — Upload 멀티 스텝 흐름 인디케이터.
 *
 * @param {{
 *   steps: Array<{ key: string, label: string }>,
 *   currentIndex: number,
 * }} props
 */
export function Stepper({ steps, currentIndex }) {
  return (
    <ol className="stepper" aria-label="진행 단계">
      {steps.map((step, idx) => {
        const isActive = idx === currentIndex;
        const isDone = idx < currentIndex;
        const cls = [
          'stepper__item',
          isActive ? 'stepper__item--active' : '',
          isDone ? 'stepper__item--done' : '',
        ]
          .filter(Boolean)
          .join(' ');

        return (
          <li key={step.key} className={cls}>
            <span className="stepper__num">{isDone ? '✓' : idx + 1}</span>
            <span>{step.label}</span>
            {idx < steps.length - 1 && <span className="stepper__divider" aria-hidden="true" />}
          </li>
        );
      })}
    </ol>
  );
}
