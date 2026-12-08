import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { matchesAccept } from '../lib/files';
import { FileDrop } from './FileDrop';

describe('FileDrop', () => {
  it('matches files by extension and MIME type', () => {
    expect(matchesAccept(new File([''], 'Книга.XLSX'), '.xlsx,.csv')).toBe(true);
    expect(matchesAccept(new File([''], 'фото.png', { type: 'image/png' }), 'image/*')).toBe(true);
    expect(matchesAccept(new File([''], 'нотатка.txt'), '.xlsx')).toBe(false);
    expect(matchesAccept(new File([''], 'будь-що.bin'), undefined)).toBe(true);
  });

  it('takes a file from a folder and offers the others that fit', () => {
    const onFiles = vi.fn();
    render(<FileDrop label="Файл технолога" accept=".xlsx" onFiles={onFiles} />);
    const files = ['а.xlsx', 'б.xlsx', 'readme.txt'].map((n) => new File([n], n));
    fireEvent.change(screen.getByLabelText('Файл технолога: папка'), { target: { files } });
    expect(onFiles).toHaveBeenLastCalledWith([files[0]]);
    expect(screen.getByText('Пропущено файлів, що не підходять за типом: 1.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'б.xlsx' }));
    expect(onFiles).toHaveBeenLastCalledWith([files[1]]);
  });

  it('adds many files without twins and removes one', () => {
    const onFiles = vi.fn();
    render(<FileDrop label="Файли пакета" multiple onFiles={onFiles} />);
    const a = new File(['a'], 'a.pdf');
    const b = new File(['b'], 'b.docx');
    fireEvent.change(screen.getByLabelText('Файли пакета'), { target: { files: [a, b] } });
    fireEvent.change(screen.getByLabelText('Файли пакета'), { target: { files: [a] } });
    expect(onFiles).toHaveBeenLastCalledWith([a, b]);
    fireEvent.click(screen.getByRole('button', { name: 'Прибрати «a.pdf»' }));
    expect(onFiles).toHaveBeenLastCalledWith([b]);
  });
});
