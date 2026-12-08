import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderPage } from '../test/render';
import { ExchangeProgress, ExchangeResult, type ExchangeLog } from './Integration';

const entry: ExchangeLog = {
  id: 1,
  started_at: '2026-12-05T10:00:00Z',
  direction: 'IMPORT',
  direction_title: 'Завантаження з 1С',
  source_title: 'Файл',
  status: 'DRY_RUN',
  status_title: 'Перевірка',
  user_name: 'economist',
  filename: '1c.json',
  stats: { items: { created: 3, errors: 1 }, prices: { created: 2 } },
  errors: ['ТМЦ, рядок 4: немає найменування'],
};

describe('1C exchange result', () => {
  it('explains a dry run, shows counts and errors', () => {
    renderPage(<ExchangeResult entry={entry} />);
    expect(screen.getByText(/нічого не збережено/)).toBeInTheDocument();
    expect(screen.getByText('Сировина і пакування')).toBeInTheDocument();
    expect(screen.getByText('Ціни закупівлі')).toBeInTheDocument();
    expect(screen.getByText('ТМЦ, рядок 4: немає найменування')).toBeInTheDocument();
  });
});

describe('live exchange progress', () => {
  it('shows the stage and the rows done', () => {
    renderPage(
      <ExchangeProgress
        event={{ type: 'exchange', run: 'r1', source: 'PUSH', dry_run: false, stage: 'prices', done: 500, total: 2000 }}
      />,
    );
    expect(screen.getByText('Триває обмін з 1С')).toBeInTheDocument();
    expect(screen.getByText('Ціни закупівлі: 500 з 2000')).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '25');
  });
  it('finishes at 100 %', () => {
    renderPage(
      <ExchangeProgress
        event={{ type: 'exchange', run: 'r1', source: 'FILE', dry_run: true, stage: 'done', log_id: 3, status: 'OK' }}
      />,
    );
    expect(screen.getByText('Обмін завершено')).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
  });
});
