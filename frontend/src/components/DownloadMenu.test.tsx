import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as client from '../api/client';
import { renderPage } from '../test/render';
import { DownloadMenu } from './DownloadMenu';

afterEach(() => vi.restoreAllMocks());

describe('DownloadMenu', () => {
  it('downloads the whole filtered list as PDF or Excel, without paging', async () => {
    const dl = vi.spyOn(client, 'download').mockResolvedValue();
    renderPage(<DownloadMenu path="/ingredients/" params={{ search: 'цук', kind: '', page: 3 }} name="syrovyna" />);
    fireEvent.click(screen.getByRole('button', { name: /Завантажити/ }));
    fireEvent.click(screen.getByRole('menuitem', { name: /Excel/ }));
    await waitFor(() =>
      expect(dl).toHaveBeenCalledWith(`/ingredients/?search=${encodeURIComponent('цук')}&format=xlsx`, 'syrovyna.xlsx'),
    );
    fireEvent.click(screen.getByRole('button', { name: /Завантажити/ }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'PDF' }));
    await waitFor(() => expect(dl).toHaveBeenLastCalledWith(expect.stringContaining('format=pdf'), 'syrovyna.pdf'));
  });

  it('uses the document address when it has one', async () => {
    const dl = vi.spyOn(client, 'download').mockResolvedValue();
    renderPage(<DownloadMenu doc="/recipes/1/line-recipe-pdf/?target_kg=2" name="robocha" formats={['xlsx']} />);
    fireEvent.click(screen.getByRole('button', { name: /Завантажити/ }));
    expect(screen.queryByRole('menuitem', { name: 'PDF' })).toBeNull();
    fireEvent.click(screen.getByRole('menuitem', { name: /Excel/ }));
    await waitFor(() =>
      expect(dl).toHaveBeenCalledWith('/recipes/1/line-recipe-pdf/?target_kg=2&file=xlsx', 'robocha.xlsx'),
    );
  });

  it('shows inline links in table rows', async () => {
    const dl = vi.spyOn(client, 'download').mockResolvedValue();
    renderPage(<DownloadMenu inline doc="/writeoffs/4/act/" label="Акт" name="akt" />);
    fireEvent.click(screen.getByRole('button', { name: 'Excel' }));
    await waitFor(() => expect(dl).toHaveBeenCalledWith('/writeoffs/4/act/?file=xlsx', 'akt.xlsx'));
  });
});
