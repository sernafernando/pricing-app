/** The units of each line on the screen, by product: the same one in two lines is taken in order. */
export function unitsOfLines(data, itemIds) {
  const waiting = [...(data?.enabled && !data.problem ? data.lines : [])];
  return itemIds.map((itemId) => {
    const at = waiting.findIndex(({ item_id: id }) => id === itemId);
    return at < 0 ? null : waiting.splice(at, 1)[0];
  });
}
