import { describe, expect, it } from 'vitest';
import { type LayoutFile, articleKeys, nameHint, orderPair, pairLayouts, pdfCreated } from './layoutPairs';

const item = (name: string, created = 0): LayoutFile => ({
  id: name,
  file: new File(['x'.repeat(name.length)], name, { lastModified: created }),
  created,
  pdfDate: false,
});

describe('layout pairs', () => {
  it('finds article numbers like the engine', () => {
    expect(articleKeys('9126_0190_ACME Praga.pdf')).toEqual(new Set(['91260190']));
    expect(articleKeys('91720160_ACME 2x95g.pdf')).toEqual(new Set(['91720160']));
    expect(articleKeys('Торт 650г.pdf').size).toBe(0);
  });

  it('tells the original and the new one by the name, otherwise by the date', () => {
    expect(nameHint('91720160_ACME Praga_vector_view.pdf')).toBe('original');
    expect(nameHint('91720160_ACME Praga_neue_Abbildung_vector.pdf')).toBe('new');
    // the ACME pair as the person chose it the wrong way round
    const pair = orderPair(
      item('91720160_ACME Praga_neue_Abbildung_vector.pdf', 2),
      item('91720160_ACME Praga_vector_view.pdf', 1),
    );
    expect(pair.before.file.name).toContain('vector_view');
    expect(pair.why).toBe('name');
    const byDate = orderPair(item('торт б.pdf', 20), item('торт а.pdf', 10));
    expect([byDate.before.file.name, byDate.why]).toEqual(['торт а.pdf', 'date']);
  });

  it('pairs many files by article and says what is left without a pair', () => {
    const { pairs, notes } = pairLayouts([
      item('104912_оригінал.pdf'),
      item('104912_новий.pdf'),
      item('205078_old.pdf', 1),
      item('205078_v2.pdf', 2),
      item('333444_самотній.pdf'),
      item('без артикула.pdf'),
    ]);
    expect(pairs.map((p) => [p.before.file.name, p.after.file.name])).toEqual([
      ['104912_оригінал.pdf', '104912_новий.pdf'],
      ['205078_old.pdf', '205078_v2.pdf'],
    ]);
    expect(notes).toHaveLength(2);
    expect(notes[0]).toContain('333444');
    expect(notes[1]).toContain('без артикула.pdf');
  });

  it('takes the same file only once', () => {
    const a = item('a.pdf');
    const { pairs, notes } = pairLayouts([a, { ...a, id: 'copy' }]);
    expect(pairs).toEqual([]);
    expect(notes).toHaveLength(1);
  });

  it('reads the date inside a PDF', async () => {
    const pdf = new File(["%PDF-1.7\n1 0 obj << /CreationDate (D:20240115093000+01'00') >> endobj"], 'a.pdf');
    expect(await pdfCreated(pdf)).toBe(new Date(2024, 0, 15, 9, 30, 0).getTime());
    expect(await pdfCreated(new File(['png'], 'a.png'))).toBeNull();
  });
});
