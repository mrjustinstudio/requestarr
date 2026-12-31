// A YouTube channel's address as people read it: the server sends it
// percent-encoded (handles in other alphabets), having refused control and
// direction characters.
export function readable(link) {
  try {
    return decodeURI(link);
  } catch {
    return link;
  }
}
