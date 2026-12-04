/// Public IDs include the provider so the same number never links to another dish.
String recipeSourceLabel(String id) =>
    id.startsWith('epis:') ? '농림수산식품교육문화정보원' : '식품안전나라';

Uri recipeSourceUrl(String id) => id.startsWith('epis:')
    ? Uri.https('www.data.go.kr', '/data/15057205/openapi.do')
    : Uri.https(
        'www.foodsafetykorea.go.kr',
        '/portal/cookrcp/cookrcpInfoDtl.do',
        {'menu_grp': 'MENU_NEW03', 'menu_no': '3608', 'rcp_seq': id},
      );
