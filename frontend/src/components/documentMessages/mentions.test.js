import { describe, expect, it } from 'vitest';
import { matchingPeople, mentionAt, mentionedIds, splitMentions } from './mentions';
import { PEOPLE } from '../../test/documentMessagesFixtures';

describe('mentions', () => {
  it('takes the longest name, once each, and only after an @', () => {
    expect(mentionedIds('@Ana Demo Paz y Ana Demo', PEOPLE)).toEqual([8]);
    expect(mentionedIds('@Ana Demo, @Beto Muñoz y @Ana Demo', PEOPLE)).toEqual([7, 9]);
    expect(mentionedIds('@Ana Demo', [...PEOPLE, { id: 10, name: 'Ana Demo' }])).toEqual([7, 10]); // the same name
    expect(splitMentions('Hola @Ana Demo.', PEOPLE).map((piece) => piece.text)).toEqual(['Hola ', '@Ana Demo', '.']);
  });

  it('knows what is being typed after an @, not in a mail address', () => {
    expect(mentionAt('Hola @an', 8)).toEqual({ start: 5, query: 'an' });
    expect(mentionAt('@Ana De', 7)).toEqual({ start: 0, query: 'Ana De' });
    expect(mentionAt('demo@example', 12)).toBeNull();
    expect(mentionAt('@Ana Demo ', 10)).toBeNull();
  });

  it('finds people by the start of any of their names, without accents', () => {
    expect(matchingPeople(PEOPLE, 'mun').map((p) => p.id)).toEqual([9]);
    expect(matchingPeople(PEOPLE, 'emo')).toEqual([]);
  });
});
