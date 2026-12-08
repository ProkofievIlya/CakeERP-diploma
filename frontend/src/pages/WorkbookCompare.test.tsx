import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { renderPage } from '../test/render';
import { WorkbookCompare } from './WorkbookCompare';

afterEach(() => vi.restoreAllMocks());

describe('WorkbookCompare', () => {
  it('shows what the file changes against the current versions', async () => {
    const up = vi.spyOn(client, 'upload').mockResolvedValue({
      blocks: 3,
      same: 1,
      changed: 1,
      new: 1,
      recipes: [
        {
          recipe_id: 7,
          name: 'Торт Карамель ДЕМО 650',
          kind: 'PRODUCT',
          from_1c: true,
          status: 'changed',
          version: 'v2 (Чинна)',
          sheet: 'Торт Карамель ДЕМО',
          row: 12,
          yield_before: '650.000',
          yield_after: '650.000',
          lines: [
            {
              type: 'PACK',
              name: 'Серветки силіконізовані 220мм',
              unit: 'pcs',
              before: null,
              after: '1.000',
              change: 'added',
            },
            {
              type: 'SEMI',
              name: 'крем Карамель ДЕМО',
              unit: 'g',
              before: '300.000',
              after: '350.000',
              change: 'changed',
            },
          ],
        },
      ],
      warnings: ['Торт Карамель ДЕМО!29: «Газ запайка» — у файлі немає ціни'],
    } as never);
    renderPage(<WorkbookCompare />);
    fireEvent.change(screen.getByLabelText('Файл для порівняння'), { target: { files: [new File(['x'], 'k.xlsx')] } });
    fireEvent.click(screen.getByRole('button', { name: 'Порівняти' }));
    expect(await screen.findByText('Серветки силіконізовані 220мм')).toBeInTheDocument();
    expect(screen.getByText('інша норма')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Торт Карамель ДЕМО 650' })).toHaveAttribute('href', '/recipes/7');
    expect(up).toHaveBeenCalledWith('/integration/1c/workbook/compare/', expect.any(FormData));
  });
});
