import {describe,it,expect,vi,afterEach} from 'vitest';
const f=vi.hoisted(()=>({recipe:vi.fn(),recipeRef:vi.fn(),staged:vi.fn()}));
vi.mock('../../server/modules/acgCellgen/researchLibraryRecipe.ts',()=>({researchLibraryRecipeRef:f.recipeRef,loadResearchLibraryRecipe:f.recipe}));
vi.mock('../../server/modules/acgCellgen/candidatePairedRoutes.ts',()=>({candidateStagedConfigurationRef:f.staged}));
import {candidateOptions} from '../../server/modules/acgCellgen/candidateConfig.ts';
const ref={path:'/private/fixed',sha256:'a'.repeat(64)};
describe('recipe groups in existing candidate options',()=>{
 afterEach(()=>vi.resetAllMocks());
 it('offers the pinned research group without fabricating a baseline template',async()=>{
  f.recipeRef.mockReturnValue(ref);f.staged.mockReturnValue(ref);f.recipe.mockResolvedValue({stagedConfig:ref,groups:[{id:'research',label:'Research library'}]});
  const result=await candidateOptions(null);expect(result.templates).toEqual([]);expect(result.available).toBe(false);expect(result.interactionGroups).toEqual([{id:'research',label:'Research library'}]);
 });
 it('does not offer the group when its staged worker binding changes',async()=>{
  f.recipeRef.mockReturnValue(ref);f.staged.mockReturnValue({...ref,sha256:'b'.repeat(64)});f.recipe.mockResolvedValue({stagedConfig:ref,groups:[{id:'research',label:'Research library'}]});
  expect((await candidateOptions(null)).interactionGroups).toBeUndefined();
 });
});
