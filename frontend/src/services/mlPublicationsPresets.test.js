import { describe, it, expect, vi, beforeEach } from 'vitest';
import api from './api';
import { mlPublicationsPresetsAPI } from './mlPublicationsPresets';

vi.mock('./api', () => ({ default: { get: vi.fn() } }));

describe('mlPublicationsPresetsAPI.list', () => {
  beforeEach(() => {
    api.get.mockReset();
    api.get.mockResolvedValue({ data: [] });
  });

  it('asks one view as before', async () => {
    await mlPublicationsPresetsAPI.list('metricas');
    expect(api.get).toHaveBeenCalledWith('/ml-publications/presets', { params: { vista: 'metricas' } });
  });

  it('asks several views as a repeated vista param (the server takes a list)', async () => {
    await mlPublicationsPresetsAPI.list(['producto', 'agrupado']);
    expect(api.get).toHaveBeenCalledWith('/ml-publications/presets?vista=producto&vista=agrupado');
  });
});
