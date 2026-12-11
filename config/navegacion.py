from django.http import JsonResponse
from django.utils.cache import patch_vary_headers


class NavegacionParcialMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.headers.get("X-Third-Cut") == "1":
            if response.status_code in (301, 302, 303, 307, 308):
                response = JsonResponse({"redirect": response["Location"]})
            response["Cache-Control"] = "no-store, private"
        patch_vary_headers(response, ["X-Third-Cut"])
        return response
